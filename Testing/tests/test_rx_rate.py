import os
from common import pdf_report
from common import generator as gen
from common import test_args
from common import log
from common import network_debug

import sys
import time


targs = test_args.TestArgs(testDesc="Rx Rate Test")
report = pdf_report.ClassicShipTestReport("rx_rate", targs.serial, targs.report_dir, targs.docker_sha, targs.addr)
test_fail = 0
summary_table = [ ["Description", "Rx Rate (Msps)", "Rx Channels", "Result"] ]

# Converts list of number l to a string that can be passed as an argument to another program
def list_to_arg_string(l):
    s = ""
    i = 0
    for element in l:
        s = s + str(element)
        i = i + 1
        if(len(l) != i):
            s = s + ","

    return "\"" + s + "\""

def test(it):
    global test_fail
    global summary_table
    gen.dump(it)

    # If the channels argument was set, it will override the channels specified in the generator.
    # If neither the channels arg or the generator specified the channels, fallback to four channels
    if targs.channels != None:
        rx_channels = targs.channels
    elif "rx_channels" in it:
        rx_channels = it["rx_channels"]
    else:
        rx_channels = [0,1,2,3]

    # Error code for this iteration
    iteration_result = 0

    # Collect initial values for network interfaces
    network_logger = network_debug.NetworkDebug()

    # Call cpp program to run the benchmark since it is much faster and reliable
    # rx only
    if(len(rx_channels) != 0):
        time.sleep(60) # give network card on host some time to cool down between runs
        iteration_result = os.system("/usr/lib/uhd/examples/benchmark_rate --priority high --rx_rate={} --rx_channels {}  --overrun-threshold 0 --underrun-threshold 0 --drop-threshold 0 --seq-threshold 0".format(it["rx_rate"], list_to_arg_string(rx_channels)))
    # tx only
    else:
        log.pvpkg_log_warning("RX_RATE", "No rx channels on this device. Skipping rx rate test")
        return

    # Print the difference between sysfs statistics for interfaces and ethtool -S for the relevant interfaces after running the test
    network_logger.compare_to_present()

    # Set test_fail to the return code of the first failed iteration
    if(iteration_result and not test_fail):
        test_fail = iteration_result

    result_string = "Fail" if iteration_result != 0 else "Pass"

    # Adds this iteration's results to the summary table
    summary_table.append([it["description"], "{:.2f}".format(it["rx_rate"]/1e6), str(rx_channels), result_string])

def build_report():
    report.insert_title_page("Rx Rate Test")
    report.draw_from_buffer()
    report.save()
    log.pvpkg_log_info("RX_RATE", "PDF report saved at " + report.get_filename())

def main(iterations):
    for it in iterations:
        test(it)

    report.buffer_put("text_large", "Test Summary")
    report.buffer_put("text", " ")
    report.buffer_put("table", summary_table)
    report.buffer_put("text", " ")

## SCRIPT LOGIC ##
if(targs.product == "Vaunt"):
    main(gen.crimson.lo_band().rx_rate(4))
elif(targs.product == "Avery"):
    main(gen.calamine.lo_band.rx_rate(4))
elif(targs.product == "Lily"):
    main(gen.chestnut.lo_band.rx_rate(4))
elif(targs.product == "Tate" or targs.product == "BasebandTate"):
    main(gen.cyan.lo_band.rx_rate(4))
else:
    test_fail = 1
    log.pvpkg_log_error("RX_RATE", "Error: invalid product specified")

build_report()
# sys.exit only takes values in range 0-255 benchmark_rate returns EXIT_FAILURE which may be > 255. If that happens replace the value with 1
if(test_fail > 255):
    test_fail = 1
sys.exit(test_fail)

