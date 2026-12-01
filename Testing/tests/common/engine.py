from gnuradio import analog
from gnuradio import blocks
from gnuradio import gr
import numpy as np

from . import crimson
from . import log
import threading
import multiprocessing
from multiprocessing import shared_memory
from inspect import currentframe, getframeinfo
import time
import subprocess
import sys
import datetime
import signal
from . import network_debug

# UHD IMPORT NOTE:
# "from gnuradio import uhd" intializes logging, however logging breaks across forks (multiprocessing)
# To ensure logging works correctly only import uhd from within functions that are called in the forks
# Adding "from gnuradio import uhd" would break UHD_LOG_*
# Other comments mention "UHD IMPORT NOTE" make sure they get updated if the heading changes

# Manage shared memory for vsnk samples in multiproc.-friendly way
class SharedSink:
    def __init__(self, stack):
        # The shared memory size is not dynamic, so must be calculated based on the amount of samples
        sample_count = sum([frame[1] for frame in stack])
        # Manage shared memory for the samples from within class
        self.shared_memory = shared_memory.SharedMemory(create=True, size=(sample_count * sys.getsizeof(complex())))
        self.samples=np.ndarray((sample_count,), dtype=complex, buffer=self.shared_memory.buf)

    # Shared memory must be freed when the program is done with the object
    def __del__(self):
        self.shared_memory.close()
        self.shared_memory.unlink()

    def data(self):
        return self.samples

    def set_data(self, data):
        self.samples[:] = data

def run_tx(csnk, channels, stack, sample_rate, wave_freq):

    """                                       +-----------+
    +---------+   +---------+   +---------+   |           |
    | sigs[0] |-->| heds[0] |-->| c2ss[0] |-->|ch[0]      |
    +---------+   +---------+   +---------+   |           |
    +---------+   +---------+   +---------+   |           |
    | sigs[1] |-->| heds[1] |-->| c2ss[1] |-->|ch[1]      |
    +---------+   +---------+   +---------+   |           |
                                              |           |
    +---------+   +---------+   +---------+   |           |
    | sigs[N] |-->| heds[N] |-->| c2ss[N] |-->|ch[N]      |
    +---------+   +---------+   +---------+   |      csnk |
                                              +-----------+
    """
    # See "UHD IMPORT NOTE" for why uhd is imported here
    from gnuradio import uhd

    for frame in stack: #in fund_freq.py this is tx_stack

        # Connect.
        sigs = [analog.sig_source_c(
            sample_rate, analog.GR_SIN_WAVE, wave_freq, 2.0e4, 0.0)
            for ch in channels]

        heds = [blocks.head(gr.sizeof_gr_complex, frame[1]) #block_head=(sizeofstream_dataformat, nitems)= (sizeofgr_complex, frame[1]) = (16bit I & 16bit Q, tx_stack[ , it["sample_rate"]) in fund_freq test

            for ch in channels]

        c2ss = [blocks.complex_to_interleaved_short(True)
            for ch in channels]

        flowgraph = gr.top_block()
        for channel_index in range(len(channels)):
            flowgraph.connect(sigs[channel_index], heds[channel_index])
            flowgraph.connect(heds[channel_index], c2ss[channel_index])
            flowgraph.connect(c2ss[channel_index], (csnk, channel_index))

        # Run.
        csnk.set_start_time(uhd.time_spec(frame[0])) #frame[0]= tx_stack[10, ] in fund_freq test
        blocked = signal.pthread_sigmask(signal.SIG_BLOCK, [])
        if signal.SIGTERM in blocked:
            log.pvpkg_log_warning("ENGINE", "ADGYUXC 3 SIGTERM masked")
        flowgraph.run()
        blocked = signal.pthread_sigmask(signal.SIG_BLOCK, [])
        if signal.SIGTERM in blocked:
            log.pvpkg_log_warning("ENGINE", "ADGYUXC 4 SIGTERM masked")
        #print("tx time spec is:", uhd.time_spec(frame[0]))
        for hed in heds:
            hed.reset()


def run_rx(csrc, channels, stack, sample_rate, _vsnk, timeout_occured):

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
    # See "UHD IMPORT NOTE" for why uhd is imported here
    from gnuradio import uhd

    # Connect.
    vsnk = [blocks.vector_sink_c() for ch in channels]

    flowgraph = gr.top_block()
    for channel_index in range(len(channels)):
        flowgraph.connect((csrc, channel_index), vsnk[channel_index])

    # Run. The flowgraph must be started before stream commands are sent.
    flowgraph.start()

    for frame in stack: #rx_stack in fund_freq
        cmd = uhd.stream_cmd_t(uhd.stream_mode_t.STREAM_MODE_NUM_SAMPS_AND_DONE)
        cmd.num_samps = frame[1] #frame[1]= rx_stack[( , it["sample_count"])] in fund_freq
        cmd.stream_now = False
        #print(frame[0])
        cmd.time_spec = uhd.time_spec(frame[0]) #frame[0]=rx_stack[ 10.005, ] in fund_freq
        csrc.issue_stream_cmd(cmd)
        #print("rx stack time is:", cmd.time_spec)

    # Wait for completion.
    total_sample_count = sum([frame[1] for frame in stack])

    expected_duration = stack[0][0] + (stack[0][1]/sample_rate) #stack[0][0] is start and stack[0][1] is the sample count
    timeout_time = time.clock_gettime(time.CLOCK_MONOTONIC) + expected_duration + 10

    # Usually, all vsnks will be finished at the same time so we can just check vsnk[0], but sometimes the others are slightly behind.
    # Make sure all channels have finished or timeout if not enough samples on any of them.
    vsnk_iter=0
    vsnk_full=False
    while not vsnk_full:
        if len(vsnk[vsnk_iter].data()) < total_sample_count:
            # Throw error if we've exceeded the timeout. Otherwise, continue waiting for the samples.
            if (time.clock_gettime(time.CLOCK_MONOTONIC) > timeout_time):
                log.pvpkg_log_error("ENGINE",
                    "UHD failed to provide the expected number of samples before Rx timeout. SAMPS RECEIVED: {}, SAMPS EXPECTED: {}"
                        .format(str(len(vsnk[vsnk_iter].data())), str(total_sample_count)))
                timeout_occured.set()
                break
            else:
                time.sleep(0.1)
        else:
            # If the last vsnk has all samples at this point they all do
            if vsnk_iter == (len(vsnk) - 1):
                vsnk_full=True
            # Increment the vsnk_iter to check if the next channel has all samples
            vsnk_iter = vsnk_iter + 1

    blocked = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    if signal.SIGTERM in blocked:
        log.pvpkg_log_warning("ENGINE", "ADGYUXC 2 SIGTERM masked")

    flowgraph.stop()
    flowgraph.wait()

    # Cannot return from thread so extend instead.
    _vsnk.extend(vsnk)


# Multiprocess is needed for the ability to terminate, but tx and rx must be in the same process as each other
# run_helper is run as it's own process, which then spawns tx and rx threads
def run_helper(channels, wave_freq, tx_gain, rx_gain, tx_stack, rx_stack, tx_duration, rx_duration, tx_sample_rate, rx_sample_rate, tx_center_freq, rx_center_freq, sink_arr, addr, tx_lo_offset=None, rx_lo_offset=None):
    from . import crimson

    # Calling pthread_sigmask with an empty set changes nothing and returns the current mask,
    # here for the helper's main thread.
    blocked = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    if signal.SIGTERM in blocked:
        log.pvpkg_log_warning("ENGINE", "ADGYUXC 1 SIGTERM masked")

    rx_timeout_occured = threading.Event()

    vsnk = [] # Will be extended when using stacked commands.
    tx_thread = None
    rx_thread = None

    # Prepare thread
    if tx_stack != None:
        csnk = crimson.get_snk_s(channels, tx_sample_rate, tx_center_freq, tx_gain, addr, tx_lo_offset)
        tx_thread = threading.Thread(target = run_tx, args = (csnk, channels, tx_stack, tx_sample_rate, wave_freq))

    if rx_stack != None:
        csrc = crimson.get_src_c(channels, rx_sample_rate, rx_center_freq, rx_gain, addr, rx_lo_offset)
        rx_thread = threading.Thread(target = run_rx, args = (csrc, channels, rx_stack, rx_sample_rate, vsnk, rx_timeout_occured))

    # Start threads
    if(tx_thread != None):
        tx_thread.start()
    if(rx_thread != None):
        rx_thread.start()

    # Wait in case the
    time.sleep(5)


    # Wait for thread to finish with a timeout
    if(tx_thread != None):
        tx_thread.join(tx_duration + 10)
    # The data timeout is expected + 10s, make sure the control timeout is longer
    if(rx_thread != None):
        rx_thread.join(rx_duration + 20)

    # Check if thread finished
    # Timeouts here indicate that something was hanging
    if(tx_thread != None):
        if(tx_thread.is_alive()):
            log.pvpkg_log_error("ENGINE", "Tx flowgraph timeout")
            raise Exception ("TX CONTROL TIMED OUT")

    if(rx_thread != None):
        if(rx_thread.is_alive()):
            log.pvpkg_log_error("ENGINE", "Rx flowgraph timeout")
            raise Exception ("RX CONTROL TIMED OUT")

    # A timeout here means insufficent data was received
    if rx_timeout_occured.is_set():
        log.pvpkg_log_error("ENGINE", "Timeout while waiting for sufficient rx data")
        raise Exception ("RX DATA TIMED OUT")

    if rx_stack != None:
        # Copy samples for each channel into shared memory from SharedSink object
        for i, snk in enumerate(vsnk):
            sink_arr[i].set_data(snk.data())


def run(channels, wave_freq, sample_rate, center_freq, tx_gain, rx_gain, tx_stack, rx_stack, addr):
    # Collect initial values for network interfaces
    network_logger = network_debug.NetworkDebug()

    vsnk = []
    tx_duration = 0
    rx_duration = 0

    # Calculate expected duration times of threads
    if tx_stack != None:
        # Expected tx duration = start time of last burst + (length of last burst / sample rate)
        tx_duration = tx_stack[-1][0] + (tx_stack[-1][1] / sample_rate)

    if rx_stack != None:
        # Create SharedSink object for each channel to hold all the samples in shared memory between processes
        vsnk=[SharedSink(rx_stack) for _ in channels]
        # Expected rx duration = start time of last burst + (length of last burst / sample rate)
        rx_duration = rx_stack[-1][0] + (rx_stack[-1][1] / sample_rate)

    ctx = multiprocessing.get_context("fork")
    # Start process to run tx and rx
    helper_process = ctx.Process(target = run_helper, kwargs = {
        "channels": channels,
        "wave_freq": wave_freq,
        "tx_gain": tx_gain,
        "rx_gain": rx_gain,
        "tx_stack": tx_stack,
        "rx_stack": rx_stack,
        "tx_duration": tx_duration,
        "rx_duration": rx_duration,
        "tx_sample_rate": sample_rate,
        "rx_sample_rate": sample_rate,
        "tx_center_freq": center_freq,
        "rx_center_freq": center_freq,
        "sink_arr": vsnk,
        "addr": addr,
    })
    helper_process.start()

    # Wait for helper process to finish or timeout
    time_limit = max(tx_duration, rx_duration) + 30
    helper_process.join(time_limit)

    # Print the difference between netstat -i and ethtool -S for the relevant interfaces after running the test
    network_logger.compare_to_present()

    flowgraph_timeout = False
    # If the process has finished
    if(not helper_process.is_alive()):
        # If the test ran successfully
        if(helper_process.exitcode == 0):
            # Return collected data
            return vsnk
        else:
            # An error (probably rx data timeout) while running the flowgraph
            log.pvpkg_log_error("ENGINE", "Error while running flowgraph")
            raise Exception ("flowgraph error")
    else:
        log.pvpkg_log_error("ENGINE", "Flowgraph timeout. UHD appears to be hanging forever. Issuing SIGTERM")
        flowgraph_timeout = True
        # Issue SIGTERM
        helper_process.terminate()
        # Wait for process to close
        helper_process.join(30)

    flow_sigterm_timeout = False
    if(helper_process.is_alive()):
        log.pvpkg_log_error("ENGINE", "Flowgraph still hanging after issuing SIGTERM. Issuing SIGKILL")
        helper_process.kill()
        flow_sigterm_timeout = True
        # Wait for process to close
        helper_process.join(30)

    if(helper_process.is_alive()):
        log.pvpkg_log_error("ENGINE", "Flowgraph still hanging after issuing SIGKILL")
        raise Exception ("flowgraph SIGKILL timeout")
    elif(flow_sigterm_timeout):
        raise Exception ("flowgraph SIGTERM timeout")
    elif(flowgraph_timeout):
        raise Exception ("flowgraph timeout")

    # Unreachable error message in case of a mistake during the previous elif series
    else:
        log.pvpkg_log_error("ENGINE", "No valid data but no flowgraph error detected. This should be unreachable")
        raise Exception ("Unexpected error")


def manual_tune_run(channels, wave_freq, tx_sample_rate, rx_sample_rate, tx_center_freq, tx_lo_offset, rx_center_freq, rx_lo_offset, tx_gain, rx_gain, tx_stack, rx_stack, addr):
    # Collect initial values for network interfaces
    network_logger = network_debug.NetworkDebug()

    # Create SharedSink object for each channel to hold all the samples in shared memory between processes
    vsnk=[SharedSink(rx_stack) for _ in channels]
    # Expected tx duration = start time of last burst + (length of last burst / sample rate)
    tx_duration = tx_stack[-1][0] + (tx_stack[-1][1] / tx_sample_rate)
    rx_duration = rx_stack[-1][0] + (rx_stack[-1][1] / rx_sample_rate)

    ctx = multiprocessing.get_context("fork")
    # Start helper process to manage tx/rx threads
    helper_process = ctx.Process(target = run_helper, kwargs = {
        "channels": channels,
        "wave_freq": wave_freq,
        "tx_gain": tx_gain,
        "rx_gain": rx_gain,
        "tx_stack": tx_stack,
        "rx_stack": rx_stack,
        "tx_duration": tx_duration,
        "rx_duration": rx_duration,
        "tx_sample_rate": tx_sample_rate,
        "rx_sample_rate": rx_sample_rate,
        "tx_center_freq": tx_center_freq,
        "rx_center_freq": rx_center_freq,
        "tx_lo_offset": tx_lo_offset,
        "rx_lo_offset": rx_lo_offset,
        "sink_arr": vsnk,
        "addr": addr,
    })
    helper_process.start()

    # Wait for helper process to finish or timeout
    time_limit = max(tx_duration, rx_duration) + 30
    helper_process.join(time_limit)

    # Print the difference between netstat -i and ethtool -S for the relevant interfaces after running the test
    network_logger.compare_to_present()

    flowgraph_timeout = False
    # If the process has finished
    if(not helper_process.is_alive()):
        # If the test ran successfully
        if(helper_process.exitcode == 0):
            # Return collected data
            return vsnk
        else:
            # An error (probably rx data timeout) while running the flowgraph
            log.pvpkg_log_error("ENGINE", "Error while running flowgraph")
            raise Exception ("flowgraph error")
    else:
        log.pvpkg_log_error("ENGINE", "Flowgraph timeout. UHD appears to be hanging forever. Issuing SIGTERM")
        flowgraph_timeout = True
        # Issue SIGTERM
        helper_process.terminate()
        # Wait for process to close
        helper_process.join(30)

    flow_sigterm_timeout = False
    if(helper_process.is_alive()):
        log.pvpkg_log_error("ENGINE", "Flowgraph still hanging after issuing SIGTERM. Issuing SIGKILL")
        helper_process.kill()
        flow_sigterm_timeout = True
        # Wait for process to close
        helper_process.join(30)

    if(helper_process.is_alive()):
        log.pvpkg_log_error("ENGINE", "Flowgraph still hanging after issuing SIGKILL")
        raise Exception ("flowgraph SIGKILL timeout")

    elif(flow_sigterm_timeout):
        raise Exception ("flowgraph SIGTERM timeout")

    elif(flowgraph_timeout):
        raise Exception ("flowgraph timeout")

    # Unreachable error message in case of a mistake during the previous elif series
    else:
        log.pvpkg_log_error("ENGINE", "No valid data but no flowgraph error detected. This should be unreachable")
        raise Exception ("Unexpected error")


