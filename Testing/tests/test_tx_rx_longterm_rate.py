from common import generator as gen
from common import pdf_report
from common import test_args
from common import log
from common import network_debug
import sys
import time
import subprocess
import re

targs = test_args.TestArgs(testDesc="Tx Rx Long-term Streaming Rate Test")
report = pdf_report.ClassicShipTestReport(
    "tx_rx_longterm_rate",
    targs.serial,
    targs.report_dir,
    targs.docker_sha,
    targs.addr
    )

test_fail = 0

def test(it) -> int:
    global test_fail
    gen.dump(it)

    # If the channels argument was set, it will override the channels specified in the generator.
    # If neither the channels arg or the generator specified the channels, fallback to four channels
    if targs.channels != None:
        channels = targs.channels
    elif "channels" in it:
        channels = it["channels"]
    else:
        channels = [0,1,2,3]

    command = "/usr/lib/uhd/examples/benchmark_rate --tx_rate={} --rx_rate={} --tx_channels={} --rx_channels={} --duration={}".format(
        it["sample_rate"],
        it["sample_rate"],
        str(channels)[1:-1].replace(" ", ""),
        str(channels)[1:-1].replace(" ", ""),
        it["duration"],
    )

    report.buffer_put("text_large", "Test Summary")
    report.buffer_put("text", " ")

    log.pvpkg_log_info("TX_RX_LONGTERM_RATE", "Running command: " + command)

    # Collect initial values for network interfaces
    network_logger = network_debug.NetworkDebug()

    try:
        result = subprocess.check_output(command, shell=True, text=True)
    except subprocess.CalledProcessError as e: # Return is not 0
        log.pvpkg_log_error("TX_RX_LONGTERM_RATE", "Error running command")
        result = str(e.output)
        test_fail = 1
        report.buffer_put("text", "Error running command: " + command)
        report.buffer_put("text", "Test failed")
        # report.insert_title_page("Tx Rx Long-term Streaming Rate Test")
        # report.draw_from_buffer()
        # report.save()
        # print("PDF report saved at " + report.get_filename())
        # sys.exit(1)

    # Print the difference between sysfs statistics for interfaces and ethtool -S for the relevant interfaces after running the test
    network_logger.compare_to_present()

    # result = result.split("Done!\n", 1)[1]
    log.pvpkg_log_info("TX_RX_LONGTERM_RATE", "Results:" + result)

    actual_receive_rate = result.split("Testing receive rate ")[1].split("on")[0]
    actual_transmit_rate = result.split("Testing transmit rate ")[1].split("on")[0]

    test_info = [
    [
        "Target Sampling Rate",
        "Actual Receive Rate",
        "Actual Transmit Rate",
        "Duration",
        ],
    [
        str(it["sample_rate"] / 1000000) + " Msps",
        actual_receive_rate,
        actual_transmit_rate,
        str(it["duration"]) + " second(s)",
        ]
    ]

    report.buffer_put("table", test_info, "Parameters")
    report.buffer_put("text", " ")

    over_underflow_count = [["Channel", "Overflow", "Underflow"]]
    individual_lines = result.split("\n")
    for line in individual_lines:
        if ("CH" not in line):
            continue
        ch_name = line.split("CH ",1)[1][0]
        over_underflow_count.append([ch_name, re.findall('\\d+', line)[0], re.findall('\\d+', line)[1]])

    report.buffer_put("table", over_underflow_count, "Results")
    report.buffer_put("text", " ")

    benchmark_rate_summary = [["Item", "Count"]]
    # Get the potion of benchmark rate summary text
    benchmark_rate_text = result.split("Benchmark rate summary:")
    benchmark_rate_text = benchmark_rate_text[1].split("Done!")[0]
    for line in benchmark_rate_text.split("\n"):
        stripped_line = line.strip()
        if stripped_line != '':
            splitted_line = stripped_line.split(':')
            for i, cell in enumerate(splitted_line):
                splitted_line[i] = cell.strip()
            benchmark_rate_summary.append(splitted_line)

    report.buffer_put("table", benchmark_rate_summary, "Benchmark Rate Summary")
    report.buffer_put("text", " ")

    for row in over_underflow_count[1:]:
        if (int(row[1]) > 0 or int(row[2]) > 0):
            test_fail = 1

    if (test_fail):
        report.buffer_put("text", "Test failed")
    else:
        report.buffer_put("text", "Test passed")


def build_report():
    report.insert_title_page("Tx Rx Long-term Streaming Rate Test")
    report.draw_from_buffer()
    report.save()
    log.pvpkg_log_info("TX_RX_LONGTERM_RATE", "PDF report saved at " + report.get_filename())

def main(iterations):
    for it in iterations:
        time.sleep(60) # give network card on host some time to cool down between runs
        test(it)

if(targs.product == "Vaunt"):
    main(gen.crimson.lo_band().tx_rx_longterm_rate())
elif(targs.product == "Avery"):
    main(gen.calamine.lo_band.tx_rx_longterm_rate())
elif(targs.product == "Lily"):
    main(gen.chestnut.lo_band.tx_rx_longterm_rate())
elif(targs.product == "Tate" or targs.product == "BasebandTate"):
    main(gen.cyan.lo_band.tx_rx_longterm_rate())
else:
    test_fail = 1
    log.pvpkg_log_error("TX_RX_RATE", "Invalid product specified")

build_report()
sys.exit(test_fail)