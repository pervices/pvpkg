from gnuradio import blocks
from gnuradio import uhd
from gnuradio import gr

from common import crimson
from common import pdf_report
from common import test_args
from common import log
from common import network_debug

import time, sys, subprocess
import numpy as np

# This test does not use the engine as it only tests the RX

def main():
    targs = test_args.TestArgs(testDesc="Rx Sample Count Test")
    failed = 0 # flag for marking fails

    global report

    report = pdf_report.ClassicShipTestReport("rx_stack", targs.serial, targs.report_dir, targs.docker_sha, targs.addr)
    if(targs.product == 'Tate' or targs.product == "BasebandTate"):
        report.insert_title_page("Cyan RX Sample Count Test")
        # Cyan NRNT Setup.
        # If the channels argument was set, it will override the default four channels.
        if targs.channels != None:
            channels = targs.channels
        else:
            channels = np.array([0,1,2,3])

        sample_rate = 100e6
        sample_count = 4096

        # Cyan acts as a source by providing complex float samples.
        csrc = crimson.get_src_c(channels, sample_rate, 100e6, 1.0, targs.addr)

    elif(targs.product == 'Lily'):
        report.insert_title_page("Chestnut RX Sample Count Test")
        # Chestnut Setup.
        # If the channels argument was set, it will override the default four channels.
        if targs.channels != None:
            channels = targs.channels
        else:
            channels = np.array([0,1,2,3])

        sample_rate = 100e6
        sample_count = 4096

        # Chestnut acts as a source by providing complex float samples.
        csrc = crimson.get_src_c(channels, sample_rate, 100e6, 1.0, targs.addr)

    elif(targs.product == "Vaunt"):
        report.insert_title_page("Crimson RX Sample Count Test")
        # Crimson TNG Setup.
        # If the channels argument was set, it will override the default four channels.
        if targs.channels != None:
            channels = targs.channels
        else:
            channels = np.array([0,1,2,3])

        # Need to support Crimson tests for 300msps and 325msps
        valid_system_rates = [300e6, 325e6]
        # The unit sample rate. Used to calculate appropriate values for both 300msps and 325msps tests.
        system_rate = int(float(subprocess.check_output("uhd_usrp_info -f | grep 'System sample rate:' | cut --complement -d ':' -f1", shell=True)))
        # Default to 325msps if any unexpected value was returned
        if system_rate not in valid_system_rates:
            system_rate = 325e6

        sample_rate = int(system_rate / 16)
        sample_count = 4096

        # Crimson TNG acts as a source by providing complex float samples.
        csrc = crimson.get_src_c(channels, sample_rate, 15e6, 1.0, targs.addr)

    elif(targs.product == "Avery"):
        report.insert_title_page("Calamine RX Sample Count Test")
        # Calamine Setup.
        # If the channels argument was set, it will override the default four channels.
        if targs.channels != None:
            channels = targs.channels
        else:
            channels = np.array([0,1,2,3])

        sample_rate = 300e6/16
        sample_count = 4096

        # Calamine acts as a source by providing complex float samples.
        csrc = crimson.get_src_c(channels, sample_rate, 15e6, 1.0, targs.addr)

    else:
        log.pvpkg_log_error("RX_STACK", "Unrecognized product argument")
        failed = 1

    test_table = [
        ['Channel', 'Expected Sample Count', 'Actual Sample Count', 'Result']
    ]

    # Vector buffer that accepts complex float samples.
    vsnk = [blocks.vector_sink_c() for channel in channels]

    """
    +-----------+
    |           |   +---------+
    |      ch[0]|-->| vsnk[0] |
    |           |   +---------+
    |           |   +---------+
    |      ch[1]|-->| vsnk[1] |
    |           |   +---------+
    |           |
    |           |   +---------+
    |      ch[N]|-->| vsnk[N] |
    | csrc      |   +---------+
    +-----------+
    """

    # Collect initial values for network interfaces
    network_logger = network_debug.NetworkDebug()

    flowgraph = gr.top_block()
    for ch in range(len(channels)):
        flowgraph.connect((csrc, ch), vsnk[ch])

    # The flowgraph must be started before commands are sent.
    flowgraph.start()

    # Enqueue one RX command every second starting at <start> and ending at <end> times.
    csrc.set_time_now(uhd.time_spec(0.0))
    start = 3       #Start Time
    end = 8         #End Time
    interval = 1    #Increment time (Wait this long between subsequent Rx commands)

    interval_additional_delay_coefficient = 0.1          # Time at which we poll between Rx commands
    for second in range(start, end, interval):
        cmd = uhd.stream_cmd_t(uhd.stream_mode_t.STREAM_MODE_NUM_SAMPS_AND_DONE)
        cmd.num_samps = sample_count
        cmd.stream_now = False
        cmd.time_spec = uhd.time_spec(second)
        csrc.issue_stream_cmd(cmd)

    # Poll for incoming RX commands and print the length of the vector sink.
    for sec in range(end):
        for ch, channel in enumerate(channels):
            #print(channel)
            log.pvpkg_log("%d: %d: %d" % (channel, sec, len(vsnk[ch].data())))
            log.pvpkg_log(len(vsnk[ch].data()))
            #Populate slot 1 of that array with the sample count for that time interval
        time.sleep(interval+interval*interval_additional_delay_coefficient)

    #Poll for incoming RX commands and print the length of the vector sink.

    #make a pass/fail object that defaults true;
    # Cleanup and validate.
    flowgraph.stop()
    flowgraph.wait()

    # Print the difference between sysfs statistics for interfaces and ethtool -S for the relevant interfaces after running the test
    network_logger.compare_to_present()

    #Test 1: assure length of all Rx samples received are as expected
    for ch, channel in enumerate(channels):
        expect_sample_count = sample_count * (end - start)
        actual_sample_count = len((vsnk[ch].data()))

        log.pvpkg_log_info("RX_STACK", "The expected sample count and the actual sample count are: {} {}".format(expect_sample_count,actual_sample_count))
        test_table.append([str(channel), str(expect_sample_count), str(actual_sample_count), bool_to_passfail(expect_sample_count == actual_sample_count)])

        #Assert that both are true (or make a global pass bool)
        try:
            assert expect_sample_count == actual_sample_count
        except:
            failed = 1

    report.insert_text_large("Test Results")
    report.insert_table(test_table, 20)

    report.save()
    log.pvpkg_log_info("RX_STACK", "PDF report saved at " + report.get_filename())

    if (failed == 1):
        sys.exit(1)

def bool_to_passfail(input) -> str:
    if (input):
        return 'Pass'
    return 'Fail'

if __name__ == '__main__':
    main()

