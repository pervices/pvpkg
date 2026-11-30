#IMPORTING LIBRARIES AND MODULES
#Per Vices Imports
from common import sigproc
from common import engine
from common import generator as gen
from common import log
from common import pdf_report
from common import test_args

#Basic imports
import time, datetime
import os
import sys
import re
import subprocess
import threading
import argparse
import numpy as np
import matplotlib
matplotlib.use("TkAgg") #Manually setting up matplotlib to uge the TkAGG in the bkgrd
from matplotlib import rcParams
from sigfig import round as sig

#Plot and Data imports
import matplotlib.pyplot as plt
from io import BytesIO

from scipy.signal.windows import blackman
from scipy.fft import fft, fftfreq, fftshift
from scipy import signal
from scipy.optimize import curve_fit
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Drawing
from svglib.svglib import svg2rlg
from scipy.signal import find_peaks

import traceback

begin_cutoff_waves = 20 #how many waves to cut off before tracking data
num_output_waves = 2 #Number of waves to print on the graphs
snr_min_check = 20 #Minimum signal to noise ratio in dBc
sigfigs = 3 #Number of significant digits to display

#Frequency offset threshold
freq_check_threshold = 1 #Allowable difference in wave frequency from the target

spur_check_threshold = 20 #Minimum acceptable difference between the desired signal and the strongest spur

gain_check_threshold = 5 #The maximum allowable difference in gain between channels

strict_mode = False

#num_channels = 4 #The number of channels to test. Default set to 4. Will test ch a, ch b, ...


targs = test_args.TestArgs(testDesc="A basic loopback test verifying gain/frequency tuning works")

np.set_printoptions(legacy='1.25')
matplotlib.rcParams['svg.fonttype'] = 'none'

#USER SET VARIABLES
channel_names = []

serial_num = targs.serial
device_ip = targs.addr #default in this file used to be 192.168.10.2 but since we are using test_args.py now default is set to none

#Validates num_output_waves
try:
    assert 1 <= num_output_waves <= 4
except AssertionError:
    log.pvpkg_log_error("SHIPTEST", "Can only display 1 to 4 waves per graph. Try again: ")
    num_output_waves = int(input("How many waves do you want shown on IQ graphs? "))
except ValueError:
    log.pvpkg_log_error("SHIPTEST", "Please only input integers. Try again: ")
    num_output_waves = int(input("How many waves do you want shown on IQ graphs? "))

# Validate number of sigfigs
try:
    assert 1 <= sigfigs <= 5
except ValueError:
    sys.exit("ERROR: Please only input integers. Try again: ")
except AssertionError:
    sys.exit("ERROR: For formatting, please input a value within 1 to 5. Try again:")

#Making file and doc title
date = datetime.datetime.now() 
formattedDate = date.isoformat("-", "minutes").replace(':',"-")
file_title = "ship_report_" + serial_num + "_" + formattedDate + ".pdf"
doc_title = "ship_report_" + serial_num + "_" + formattedDate

#SETTING UP PATH DIRECTORIES
current_dir = os.getcwd()
output_dir = current_dir + "/ship_reports"
os.makedirs(output_dir, exist_ok=True)

#Asking what test to run and how many channels to run
#NOTE: I think this could be expanded to just choosing which channels on the unit to test
product = targs.product #UPDATE HERE
try:
    if (product != "Tate" and product != "Vaunt" and product != "Avery" and product != "Lily" and product != "BasebandTate"):
        raise(ValueError)
except:
    sys.exit("Invalid product. Only v (Vaunt), t (Tate), l (Lily), a (Avery) and b (BasebandTate) are supported")

channel_names = ["A", "B", "C", "D", "E", "F", "G", "H"]

if(product == "Vaunt"):
    max_channels = 4
elif(product == "Avery"):
    max_channels = 4
elif(product == "Tate"):
    max_channels = 4
elif(product == "Lily"):
    max_channels = 4
elif(product == "BasebandTate"):
    max_channels = 8

if targs.channels != None:
    channel_list = targs.channels # Channel list used for testing. Example [2 4]
    num_channels= len(channel_list) # The number of channels to test. 
else: 
    channel_list=None
    num_channels=max_channels 

try:
    assert 1 <= num_channels <= max_channels
except AssertionError:
    sys.exit("ERROR: Invalid number of channels selected")

if channel_list != None:
    channel_names = [channel_names[c] for c in channel_list]
    for c in channel_list:
        try:
            assert 0 <= c < max_channels
        except:
            sys.exit("ERROR: One of the channel numbers selected exceeds the number of channels available.")
else:
    channel_names = channel_names[0:num_channels]

if(product == "Vaunt"):
    generate = gen.ship_test_crimson(num_channels)
elif(product == "Avery"):
    generate = gen.ship_test_calamine(num_channels)
elif(product == "Tate"):
    generate = gen.ship_test_cyan(num_channels)
elif(product == "Lily"):
    generate = gen.ship_test_chestnut(num_channels)
elif(product == "BasebandTate"):
    generate = gen.ship_test_cyanbaseband(num_channels)

if(os.system(f'ping {device_ip} -c 1') != 0):
    # 0 exit code is successful ping - the reboot did not work
    log.pvpkg_log_error("SHIPTEST", "[FAILURE]: unit did not respond to ping.")
    sys.exit(1)
#Make sure the unit can be rebooted by software - if not usually caused by pinched wire during assembly
#issue the reboot command, note that it sets the reboot 1 minute in the future
os.system(f'sshpass -p dev0 ssh -ttq -o ConnectTimeout=10 dev0@{device_ip} -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "echo dev0 | sudo -S shutdown --reboot +1"')
#experimentally on a Crimson RTM12 unit it took about 68 seconds for the reboot to trigger
time.sleep(70)
#the unit should be rebooting, make sure ping to MGMT fails
if(os.system(f'ping {device_ip} -c 1') == 0):
    # 0 exit code is successful ping - the reboot did not work
    log.pvpkg_log_error("SHIPTEST", "[FAILURE]: after reboot command, unit still responded to ping.")
    sys.exit(1)

log.pvpkg_log_info("SHIPTEST", "Waiting for reboot to complete")
#wait for the unit to come back up

server_up = False
elapsed = 0
while (server_up == False and elapsed < 180):
    if(os.system('uhd_find_devices 2>/dev/null')== 0):
        server_up = True
    else:
        time.sleep(1)
        elapsed += 1
if(server_up):
    log.pvpkg_log_info("SHIPTEST", "reboot complete")
else:
    log.pvpkg_log_error("SHIPTEST", "[FAILURE]: after reboot, SDR did not come back online before timeout.")
    sys.exit(1)

#Using the terminal to pull unit info
# os.system('rm ' + current_dir + '/shiptest_out.txt')
os.system('touch shiptest_out.txt')
os.system('uhd_usrp_info  -s > shiptest_out.txt')

#Using terminal grep to set unit data
server_ver = subprocess.getstatusoutput("cat shiptest_out.txt | grep Revision | cut --complement -d ':' -f1 | tr -d [:blank:] ")[1]
fpga_ver = subprocess.getstatusoutput("cat shiptest_out.txt | grep 'FPGA' | cut --complement -d ':' -f1")[1]
UHD_ver = subprocess.getstatusoutput("cat shiptest_out.txt | grep 'UHD' | grep -o -P '(?<=-g).*$'")[1]
unit_name = subprocess.getstatusoutput("cat shiptest_out.txt | grep 'Device Type' | cut --complement -d ':' -f1")[1]
unit_time = subprocess.getstatusoutput("cat shiptest_out.txt | grep -m1 'Date' | cut --complement -d ':' -f1")[1]
unit_rtm = subprocess.getstatusoutput("cat shiptest_out.txt | grep 'RTM' | cut --complement -d ':' -f1")[1]

#organizing info in order of time, tx, and rx using gterminal grep
os.system('uhd_usrp_info --all > shiptest_out.txt')
os.system("touch hold.txt")
os.system("grep '0/time/fw_version' shiptest_out.txt -A 15 > hold.txt")

''' 
    Setting up eeprom check
 EEPROM errors are detected when there is no board SERIAL identifier found.
 There are 2 cases where EEPROM errors must not be thrown and the program should not exit:
 Case 1: Older rtm versions that do not have EEPROM
 Case 2: Older rtm versions that have EEPROM but do not have board SERIAL identifier set up in EEPROM
    '''

eeprom_fail = False
eeprom_supported=True
serial_supported= True
rtm_version=int(subprocess.getstatusoutput("grep -m 1 'RTM:' shiptest_out.txt | cut -d ':' -f2")[1].strip())

if(product == "Vaunt"):
    if(rtm_version<8):
        eeprom_supported=False #No EEPROM
        serial_supported=False
    elif(rtm_version<12):
        serial_supported=False #EEPROM exists but no Board SERIAL identifier
elif(product == "Tate" or product == "BasebandTate"):
    if(rtm_version<3):
        eeprom_supported=False #No EEPROM
        serial_supported=False
    elif(rtm_version<6):
        serial_supported= False #EEPROM exists but no Board SERIAL identifier

def check_eeprom(raw_eep, eeprom_supported, serial_supported):
  """
    Helper function to validate raw EEPROM output against rtm version
    
    Returns:
        (should_throw_error, extracted_serial):
            - should_throw_error (bool): True if the EEPROM failed validation.
            - extracted_serial (str): "SERIAL XX" if found, otherwise "".
    """
  # Find serial indentifiers on RTMs that include serial numbers
  serial_matches = re.findall(r"SERIAL [a-zA-Z]{1,2}", raw_eep)
  extracted_serial = serial_matches[0] if len(serial_matches) == 1 else ""

  # Skip check for boards that do not have EEPROMs
  if not eeprom_supported:
    return False, extracted_serial

  # Catch for unknown and unprogrammed EEPROM messages
  is_unprogrammed = (
      not raw_eep.strip()
      or "UNKNOWN" in raw_eep
      or "not programmed" in raw_eep
  )

  # Check if the SERIAL string is missing or duplicated
  missing_serial = serial_supported and (len(serial_matches) != 1)

  should_throw_error = is_unprogrammed or missing_serial
  return should_throw_error, extracted_serial

#Setting up time array to hold board data
time = []
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Board Version' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Branch' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep -m1 'Revision' | cut --complement -d 'g' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Date' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'MCU Serial' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse00' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse02' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse03' | cut --complement -d ':' -f1")[1])
time.append(subprocess.getstatusoutput("cat hold.txt | grep 'GCC' | cut --complement -d ':' -f1")[1])
time_raw = subprocess.getstatusoutput("cat shiptest_out.txt | grep time/eeprom -A 1 | tail -n 1 | cut -d ':' -f2-")[1].strip()
time_failed, time_eep = check_eeprom(time_raw, eeprom_supported, serial_supported)

if time_failed:
  log.pvpkg_log_error("SHIPTEST","Time board EEPROM not programmed! EEPROM read: {}".format(time_raw))
  eeprom_fail = True
time.append(time_eep)

#Setting up rx dictionary to hold board data
rx_info = {}
for i, name in zip(range(num_channels), channel_names): #NOTE: This might be more efficent with numpy arrays
    os.system("grep 'rx/{}/fw_version' shiptest_out.txt -A 15 > hold.txt".format(i))

    rx_info["RX: " + name] = []
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Board Version' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Branch' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep -m1 'Revision' | cut --complement -d 'g' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Date' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'MCU Serial' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse00' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse02' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse03' | cut --complement -d ':' -f1")[1])
    rx_info["RX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'GCC' | cut --complement -d ':' -f1")[1])
    rx_raw = subprocess.getstatusoutput("cat shiptest_out.txt | grep rx/{}/eeprom -A 1 | tail -n 1 | cut -d ':' -f2-".format(i))[1].strip()

    rx_failed, rx_eep = check_eeprom(rx_raw, eeprom_supported, serial_supported)

    if rx_failed:
        log.pvpkg_log_error("SHIPTEST", "RX {} EEPROM not programmed! EEPROM read: {}".format(i, rx_raw))
        eeprom_fail = True
    rx_info["RX: " + name].append(rx_eep)

#Setting up tx dictionary to hold board data
tx_info = {}
for i, name in zip(range(num_channels), channel_names):
    os.system("grep 'tx/{}/fw_version' shiptest_out.txt -A 15 > hold.txt".format(i))
    tx_info["TX: " + name] = []
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Board Version' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Branch' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep -m1 'Revision' | cut --complement -d 'g' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Date' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'MCU Serial' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse00' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse02' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'Fuse03' | cut --complement -d ':' -f1")[1])
    tx_info["TX: " + name].append(subprocess.getstatusoutput("cat hold.txt | grep 'GCC' | cut --complement -d ':' -f1")[1])
    tx_raw = subprocess.getstatusoutput("cat shiptest_out.txt | grep tx/{}/eeprom -A 1 | tail -n 1 | cut -d ':' -f2-".format(i))[1].strip()

    tx_failed, tx_eep = check_eeprom(tx_raw, eeprom_supported, serial_supported)

    if tx_failed:
    # Logging tx_raw so the error message shows the actual failure (e.g."UNKNOWN: EEPROM not programmed")
        log.pvpkg_log_error("SHIPTEST", "TX {} EEPROM not programmed! EEPROM read: {}".format(i, tx_raw))
        eeprom_fail = True
    tx_info["TX: " + name].append(tx_eep)

#Removing the temp files from the systems
os.system("rm hold.txt")
os.system("rm shiptest_out.txt")

if eeprom_fail:
    log.pvpkg_log_error("SHIPTEST", "[FAILURE]: Not all board EEPROMs are programmed correctly.")
    sys.exit(1)

#Globals that will be changed later in the code - all -1 currently because they are dependent on the generator code
center_freq = -1
sample_rate = -1
sample_count = -1
tx_gain = -1
rx_gain = -1
being_cutoff = -1
summary_info = [] #[iteration][[freq][amplitude][snr]]

#page variables
page_count = 1
pages_per_superplot = int(np.ceil(num_channels/8))
multi = (pages_per_superplot > 1)
#Page total based on the unit tested
page_total = ((2*pages_per_superplot)+2)*(8*(product == "Vaunt") + 8*(product == "Avery") + 6*(product == "Tate") + 6*(product == "Lily") + 6*(product == "BasebandTate")) + pages_per_superplot

logo_path = current_dir + "/pervices-logo.svg"
header_img = svg2rlg(logo_path) if os.path.isfile(logo_path) else None
if header_img is None:
    log.pvpkg_log_error("SHIPTEST", "Could not load logo " + logo_path)
    sys.exit(1)

#Formatting Variables - just so they're easily accessible
python_to_inch = 72
font = "Times-Roman"
gen_font_size = 12
bold_font = "Times-Bold"
rcParams['agg.path.chunksize'] = 115

matplotlib.rcParams['svg.fonttype'] = 'none'

def drawVector(pdf, image, x, y, w, h):
    '''Draws a vector Drawing (from svg2rlg) scaled into the box at (x, y) with size w x h.
    Raster images are rejected so they can't silently bloat the PDF.
    PARAMS: pdf, image, x, y, w, h
    RETURNS: NONE'''

    if not isinstance(image, Drawing):
        raise TypeError("shiptest only accepts vector images (reportlab Drawing), got {}"
                        .format(type(image).__name__))
    # Save current state so we can restore it later
    pdf.saveState()
    # Translate, scale, then draw the SVG
    pdf.translate(x, y)
    pdf.scale(w / image.width, h / image.height)
    renderPDF.draw(image, pdf, 0, 0)
    # Restore the previous state to avoid size effects
    pdf.restoreState()

# XObject used to store the logo so it only needs to be stored once per PDF
logo_form_canvas = None

def drawLogo(pdf, x, y, w, h):
    '''Draws the logo into the box at (x, y) with size w x h
    PARAMS: pdf, x, y, w, h
    RETURNS: NONE'''

    global logo_form_canvas
    if logo_form_canvas is not pdf:
        # Build the form at the logo's native size, origin (0, 0)
        pdf.beginForm("pervices_logo")
        renderPDF.draw(header_img, pdf, 0, 0)
        pdf.endForm()
        logo_form_canvas = pdf
    # Save current state so we can restore it later
    pdf.saveState()
    # Translate, scale, then draw the SVG
    pdf.translate(x, y)
    pdf.scale(w / header_img.width, h / header_img.height)
    pdf.doForm("pervices_logo")
    # Restore the previous state to avoid size effects
    pdf.restoreState()

def addRunHeader(report, it):
    '''Creates a header for each Run Page and the page number
    PARAMS: report, it name
    RETURNS: None'''

    clean_unit= unit_name.strip()
    report.insert_text_large(f"Run Number {it} - Loopback On {clean_unit}")
    data = [
        ["Center Freq (Hz)", "Wave Freq (Hz)", "Sample Rate (SPS)", "Sample Count", "TX Gain (dB)", "RX Gain (dB)"],
        [center_freq, wave_freq, sample_rate, sample_count, tx_gain, rx_gain]
    ]
    report.insert_table(data, x_offset=0, fontsize=8)

def subPlotFFTs(x, y, ax, title, max_four, nf):
    '''Plots the FFT subplots all in the same format
    PARAMS: x, y, ax, imag, title
    RETURNS: NONE'''

    ax.set_title(title)
    ax.set_xlim(min(x), max(x))
    fft, = ax.plot(x, y, "-", color='crimson')
    ax.axhline(nf, markersize=0.5, alpha=0.3, label="Noise Floor")

    for i in range(len(max_four)):
        ax.plot(max_four[i][0], max_four[i][1], "x", label="Peak {}".format(i+1))

    return fft

def subPlotIQs (x, real,imag, best_fit_real, best_fit_imag, offset_real, offset_imag, ax, title, period):
    '''Plots the IQ subplots all in the same format
    PARAMS: x, real, ax, imag, best_fit_real, best_fit_imag, title
    RETURNS: NONE'''

    ax.set_title(title)

    ax.axhline(y = offset_imag, markersize=0.025, color='indigo', alpha=0.4, label='Imaginary Offset')
    ax.axhline(y = offset_real, markersize=0.025, color='red', alpha=0.4, label='Real Offset')
    ax.plot(x, best_fit_imag, '-', markersize=0.1, color='darkmagenta', label="Imaginary Best Fit")
    bf_r, = ax.plot(x, best_fit_real, '-', markersize=0.1, color='indianred', label="Real Best Fit")
    ax.plot(x, real, '.', markersize=3, color='crimson', label="Real")
    ax.plot(x, imag, '.', markersize=3, color='purple', label="Imaginary")

    real_peaks = find_peaks(real, distance=period)
    imag_peaks = find_peaks(imag, distance=period)

    for r, i in zip(real_peaks[0], imag_peaks[0]):
        ax.axvline(x=x[r], linestyle='--', alpha=0.5, color='rosybrown', linewidth=0.8)
        ax.axvline(x=x[i], linestyle='--', alpha=0.5, color='darkslateblue', linewidth=0.8)

    # Label only the first real and imaginary peak to prevent overlapping text in the middle
    if len(real_peaks[0]) > 0:
        r0 = real_peaks[0][0]
        ax.text(
            x[r0], max(best_fit_real),
            "\u2190" + str(sig(x[r0], sigfigs=sigfigs)),
            fontsize=6, verticalalignment='bottom', clip_on=True
        )
    if len(imag_peaks[0]) > 0:
        i0 = imag_peaks[0][0]
        ax.text(
            x[i0], min(best_fit_imag),
            "\u2190" + str(sig(x[i0], sigfigs=sigfigs)),
            fontsize=6, verticalalignment='top', clip_on=True
        )

    return bf_r

def magnitude(a,b):
    '''Calculates the magnitude of the two given values
    PARAMS: a, b
    RETURNS: ans'''

    ans = np.sqrt((a**2) + (b**2))
    return ans

def isNotZero(a):
    '''returns a bool value to check if the thing is 0
    PARAMS: a
    returns: a != 0'''
    return (a != 0)

def fftValues(channel, x, real, imag, fft_xs, fft_ys):
    '''Turns the values received into values for the FFT plots
    PARAMS:
    channel: the index corresponding to the channle
    x: time of the samples
    real: real part samples for 1 channel
    imag: imaginary part of samples for 1 channel

    # The below are used as pseudo return values

    fft_xs: array containing the x values for each channel. Writes the result to the channel specified
    fft_ys: array containing the y values for each channel in dB. Writes the result to the channel specified
    '''

    #organizing data
    sort = np.argsort(x)
    sorted_real = real[sort]
    sorted_imag = imag[sort]
    x = x[sort]

    #Getting the magnitude
    mag = np.vectorize(magnitude)
    comp = np.vectorize(complex)
    fft_comp_y = comp(sorted_real, sorted_imag)*blackman(len(x))

    #Turning it into fft
    fft_data = np.fft.fft(fft_comp_y, len(x), norm="backward")
    fft_transform = np.fft.fftshift(fft_data)
    fft_y = abs(mag(fft_transform.imag, fft_transform.real))

    #Transform to dB - code incase there are zero values, but haven't needed to use in a while
    # bools_norms = list(map(isNotZero, norm_y))
    # np.place(norm_y, bools_norms, 20*np.log10(norm_y)) #does not log values that are 0
    fft_ys[channel] = 20*np.log10(abs(fft_y))

    #Setting up the X values
    fft_xs[channel] = np.fft.fftshift(np.fft.fftfreq(len(x), d=(sample_rate))) #NOTEL makin thing is if this is okay

    return

def plotToPdf(report):
    '''Renders the current plot figure as an SVG in memory and loads it as a
    vector Drawing for the pdf
    PARAMS: title, counter (only used to identify the plot in error messages)
    RETURNS: Drawing'''

    fig = plt.gcf()
    fig.set_size_inches(10, 4.2)

    # Limit x-axis ticks to 3 per subplot and shrink tick font so neighbors never overlap
    for ax in fig.get_axes():
        ax.xaxis.set_major_locator(plt.MaxNLocator(3))
        ax.tick_params(axis='both', labelsize=7)
        ax.title.set_fontsize(9)

    plt.tight_layout(rect=[0.03, 0.04, 0.98, 0.92])
    plt.subplots_adjust(wspace=0.35, hspace=0.45)
    stream = report.get_image_io_stream()
    plt.savefig(stream, format="svg")
    return report.get_drawing_from_svg_io_stream(stream)

def numPeaks(x, y, ampl, num):
    '''Finding the top peaks
    PARAMS: y
    RETURNS: max_four'''

    peaks, properties = find_peaks(y, distance=100,width=0.1e-9) #NOTE: What should I use as the height...
    x = np.asarray(x)
    y = np.asarray(y)

    maxs = []
    peaks_arrays = [x[peaks], y[peaks]]

    for i in range(num):
        if(len(peaks_arrays[1] != 0)):
            maxs_indiv = np.argmax(peaks_arrays[1])
            maxs.append([peaks_arrays[0][maxs_indiv], peaks_arrays[1][maxs_indiv]])
            peaks_arrays = np.delete(peaks_arrays, maxs_indiv, axis=1)
        else:
            maxs.append([0,0])

    return maxs

def noiseFloor(x, y, ampl):
    '''Intakes data to find the noise floor avge by removing top 20 peaks and averaging the rest
    PARAM: Data
    RETURNS: noise_floor_y'''

    noise_floor = numPeaks(x, y, ampl, 20)
    return noise_floor

def square(v):
    '''Squares the given values
    PARMS: V
    RETURNS: v**2'''

    return v**2

def toSNR(noise, signal):
    '''Turning the amplitudes of noise and signal and making the snr
    PARAMS:y_vals
    RETURNS: SNR in dB'''

    return (signal - np.max(noise))

def checkSNRs(snr_ratios):
    '''Checks if the given is within the SNR bounds
    PARAM:
    snr_ratios: array of signal to noise ratios
    RETURN: Boolean: False if any of the snrs are below the threshold'''

    for snr_ratio in snr_ratios:
        if snr_ratio <= snr_min_check:
            return False
    return True

def checkFreq(a):
    '''Checks if the freq is within desired location
    PARAM:
    a: The difference between that actual wave frequency and the target
    RETURN: Bool'''

    not_ch_result = np.any((a < -freq_check_threshold)|(a > freq_check_threshold ))
    return not (not_ch_result.all())

def checkSpur(peak_values, fail_threshold):
    '''Checks if the difference between the peak and the strongest spur is acceptable
    PARAM:
    desired_signal: The strength of the signal in dB
    strongest_spur: The strength of the strongest spur in dB
    RETURN: Bool'''

    for ch_peaks in peak_values:
        if ch_peaks[0][1] < (ch_peaks[1][1] + fail_threshold):
            return False
    return True

def checkGainRelative(peak_values, fail_threshold):
    '''Checks if the difference between channels is acceptable
    PARAM:
    desired_signal: The strength of the signal in dB
    strongest_spur: The strength of the strongest spur in dB
    RETURN: Bool'''

    min_gain = float('inf')
    max_gain = float('-inf')
    for ch_peaks in peak_values:
        min_gain = min(ch_peaks[0][1], min_gain)
        max_gain = max(ch_peaks[0][1], max_gain)

    return (max_gain - min_gain) <= fail_threshold

def isPass(a):
    '''Turns true into "Pass" and false into "fail"
    PARAM: a
    RETURN: Proper word'''

    if a:
        return "Pass"
    else:
        return "Fail"

def bestFit(ch, x, y_real, y_imag, expected_freq, best_fit_reals, offset_reals, ampl_reals, best_fit_imags, offset_imags, ampl_imags, ampl_vec):
    # Real
    guess = [max(y_real), expected_freq, 0.25, 0] #Based off generator code
    param, covariance  = curve_fit(waveEquation, x, y_real, p0=guess) #using curve fit to give parameters
    fit_amp = param[0]                                           #for wave equation that make a line of best fit
    fit_freq = param[1]
    fit_phase = param[2]
    fit_offset = param[3]
    best_fit = waveEquation(x, fit_amp, fit_freq, fit_phase, fit_offset) #making the line of best fit

    best_fit_reals[ch] = best_fit
    offset_reals[ch] = fit_offset
    ampl_reals[ch] = fit_amp

    # Imaginary
    guess = [max(y_imag), expected_freq, 0.25, 0] #Based off generator code
    param, covariance  = curve_fit(waveEquation, x, y_imag, p0=guess) #using curve fit to give parameters
    fit_amp = param[0]                                           #for wave equation that make a line of best fit
    fit_freq = param[1]
    fit_phase = param[2]
    fit_offset = param[3]
    best_fit = waveEquation(x, fit_amp, fit_freq, fit_phase, fit_offset) #making the line of best fit

    best_fit_imags[ch] = best_fit
    offset_imags[ch] = fit_offset
    ampl_imags[ch] = fit_amp

    ampl_vec[ch] = np.sqrt(ampl_imags[ch]**2 + ampl_reals[ch]**2)


def waveEquation(time, ampl, freq, phase, dc_offset):

    y = ampl*np.cos((2*np.pi*freq*time + phase)) + dc_offset #model for wave equation
    return y

def insertWidePlot(report, image):
    if report.cursor_y < 250:
        report.new_page()
    report.move_cursor(0, 235)
    report._draw_image(image, 36, report.cursor_y, 540, 230)

def main(iterations):

    # Changes matplotlib backend. The default ktinker does not work headless
    matplotlib.use('PDF')

    report= pdf_report.ClassicShipTestReport(
    "shiptest",
    targs.serial,
    targs.report_dir,
    targs.docker_sha,
    targs.addr
)
    report.num_channels = num_channels
    report.channel_names = channel_names
    report.channel_list = targs.channels
    report.eight_ch_title = (product == "BasebandTate" and num_channels > 4)

    report.insert_title_page("Ship Test Report: " + unit_name + " - " + serial_num)

    # Stores a list containing the 4 peaks from each fft
    # Dimmensions:
    # 0: test iteration len = len(iterations)
    # 1: channel len = number of channels
    # 2: peak pair (peak location, magnitude dB) len = 4
    peaks_list = []

    # Iteration number (not 0 indexed since it is used for labels in the pdf)
    counter = 0

    # Stores if SNR check passed for each iteration
    snr_bools = []
    # Stores if frequency check passed for each iteration
    freq_bools = []
    # Stores if spur check passed for each iteration
    spur_bools = []
    # Stores if gain check passed for each iteration
    gain_bools = []

    #start of the testing
    for it in iterations: #Will iterate per Run
        counter += 1

        #Initilize Important Arrays
        # Raw real and imaginary samples
        reals = []
        imags = []
        # Time of samples
        x_time = []

        ampl_vec = np.zeros(shape=(num_channels))

        #The data important to the real data
        best_fit_reals = [None] * num_channels
        offset_reals = np.zeros(shape=(num_channels))
        ampl_reals = np.zeros(shape=(num_channels))

        #Data i
        best_fit_imags = [None] * num_channels
        offset_imags = np.zeros(shape=(num_channels))
        ampl_imags = np.zeros(shape=(num_channels))

        # x (frequency) values of the fft for each channel
        fft_x = [None] * num_channels
        # y (magnitude) values of the fft for each channel
        fft_y = [None] * num_channels

        gen.dump(it) #pulls info from generator

        #SETING UP TESTS AND GETTING INPUTS
        global sample_rate
        sample_rate = int(it["sample_rate"])
        global sample_count
        sample_count = int(it["sample_count"])
        tx_stack = [(5.0 , sample_rate)] #Equivalent to 1 second
        rx_stack = [(5.25, sample_count)] #TODO: Maybe add the burst start times to table - or title page

        log.pvpkg_log_info("SHIPTEST", "Started data collection for run " + str(counter))

        if targs.channels != None:
            channel_list = targs.channels
        elif "channels" in it:
            channel_list = it["channels"]
        else:
            channel_list = list(range(num_channels))
        
        vsnk = engine.run(channel_list, it["wave_freq"], it["sample_rate"], it["center_freq"], it["tx_gain"], it["rx_gain"], tx_stack, rx_stack, device_ip)

        log.pvpkg_log_info("SHIPTEST", "Completed data collection for run " + str(counter))

        period_samples = int(round(1/(it["wave_freq"]/it["sample_rate"])))
        begin_cutoff = int(period_samples*begin_cutoff_waves)

        #X values
        x = np.linspace(start = begin_cutoff/sample_rate, stop = sample_count/sample_rate, num = sample_count - begin_cutoff, endpoint = True) # Vector containing time of each sample in s
        # Samples before begin_cuttoff are ignored to give time for rx to become steady,this may be uneccessary since rx starts after tx so it should be steady anyway
        x_time = np.asarray(x*1000000000) # Converts s to ns

        # Extracts the data from each channel
        for ch, channel in enumerate(vsnk):
            real = np.asarray([datum.real for datum in channel.data()])
            imag = np.asarray([datum.imag for datum in channel.data()])

            # Adds samples to an array of channel samples, ommiting the first few samples
            reals.append(real[begin_cutoff:])
            imags.append(imag[begin_cutoff:])

        #Making them all np.arrays for efficency
        # TODO: make the arrays start as numpy arrays so this conversion isn't needed
        reals = np.asarray(reals)
        imags = np.asarray(imags)

        # Threads for the finding lobf for each channel in the time domain
        time_fitting_threads = []
        fft_threads = []
        for ch in range(num_channels):
            # Starts time domain fitting threads
            time_fitting_threads.append(threading.Thread(target = bestFit, args = (ch, x, reals[ch], imags[ch], it["wave_freq"], best_fit_reals, offset_reals, ampl_reals, best_fit_imags, offset_imags, ampl_imags, ampl_vec)))
            time_fitting_threads[-1].start()

            # Starts fft threads
            fft_threads.append(threading.Thread(target = fftValues, args = (ch, x_time, reals[ch], imags[ch], fft_x, fft_y)))
            fft_threads[-1].start()

        # Determines the range of the y axis to plot
        # TODO: get max and min of the displayed range, currently it gets the max and min of everything
        amplYTop = max(reals.max(), imags.max()) * 1.1
        amplYBottom = min(reals.min(), imags.min()) * 1.1

        #Setting up the global variables to be what the test runs'
        global center_freq
        center_freq = int(it["center_freq"])
        global wave_freq
        wave_freq = int(it["wave_freq"])
        global tx_gain
        tx_gain = int(it["tx_gain"])
        global rx_gain
        rx_gain = int(it["rx_gain"])

        #This variable ensures only the number of waves requested will appear on the plots
        plotted_samples = int(period_samples*num_output_waves)

        log.pvpkg_log_info("SHIPTEST", "Waiting for time fitting")

        for thread in time_fitting_threads:
            thread.join()

        log.pvpkg_log_info("SHIPTEST", "Completed curve fitting for run " + str(counter))
        log.pvpkg_log_info("SHIPTEST", "Waiting for fft")

        # Moved here instead of later because of possible problematic interaction it matplotlib
        for thread in fft_threads:
            thread.join()

        log.pvpkg_log_info("SHIPTEST", "Completed fft for run " + str(counter))

        IQ_plots = []
        IQ_plt_img = []
        axis = []
        for z in range(pages_per_superplot):
          start, end = z * 8, min((z * 8) + 8, num_channels)
          cols_on_page = end - start

          # Use a 2x4 grid when displaying 5 to 8 channels, otherwise 1xN
          nrows = 2 if cols_on_page > 4 else 1
          ncols = 4 if cols_on_page > 4 else cols_on_page

          fig, axes = plt.subplots(nrows, ncols, squeeze=False)
          axes_flat = axes.flatten()
          plt.suptitle(
              "Individual Channels' Amplitude versus Time for Run {}".format(
                  counter
              )
          )
          fig.supxlabel("Time (nS)")
          fig.supylabel("Amplitude (fractional)")

          for idx, i in enumerate(range(start, end)):
            ax = axes_flat[idx]
            ax.set_ylim(bottom=amplYBottom, top=amplYTop, auto=False)
            subplot_title = f"Channel {channel_list[i]}"
            IQ_plots.append(
                subPlotIQs(
                    x_time[0:plotted_samples],
                    reals[i][0:plotted_samples],
                    imags[i][0:plotted_samples],
                    best_fit_reals[i][0:plotted_samples],
                    best_fit_imags[i][0:plotted_samples],
                    offset_reals[i],
                    offset_imags[i],
                    ax,
                    subplot_title,
                    period_samples,
                )
            )

          # Hide any unused subplot boxes (e.g., if running 6 channels in a 2x4 grid)
          for unused in range(cols_on_page, nrows * ncols):
            axes_flat[unused].set_visible(False)

          IQ_plt_img.append(plotToPdf(report))
          plt.close(fig)


        # Four highest points in the fft for each channel
        max_fours = []
        # noise of each channel
        noise_floor = []

        #Plotting FFT Data (not putting on page)
        #Calculating the x and y fft and finding the 5 maxs
        std = []

        fft_x = np.asarray(fft_x)
        fft_y = np.asarray(fft_y)

        for i in range(num_channels):
            max_fours.append(numPeaks(fft_x[i], fft_y[i], ampl_vec[i], 4))
            #Noise Floor and std- in db
            noise_floor.append(noiseFloor(fft_x[i], fft_y[i], ampl_vec[i]))
        max_fours = np.asarray(max_fours)
        peaks_list.append(max_fours)
        noise_floor = np.asarray(noise_floor)
        std = np.asarray(std)

        # Determines the range of the y axis to plot
        amplYTop = 1
        amplYBottom = -1
        try:
            amplYTop = fft_y[np.isfinite(fft_y)].max() * 1.1
            amplYBottom = fft_y[np.isfinite(fft_y)].min() * 1.1
        except:
            amplYTop = 1
            amplYBottom = -1

        # Plotting FFT Data
                # Plotting FFT Data
        FFT_plots = []
        FFT_plt_img = []
        for z in range(pages_per_superplot):
          start, end = z * 8, min((z * 8) + 8, num_channels)
          cols_on_page = end - start

          # Use a 2x4 grid when displaying 5 to 8 channels, otherwise 1xN
          nrows = 2 if cols_on_page > 4 else 1
          ncols = 4 if cols_on_page > 4 else cols_on_page

          fig, axes = plt.subplots(nrows, ncols, squeeze=False)
          axes_flat = axes.flatten()
          plt.suptitle("Individual Channels' FFTs for Run {}".format(counter))
          fig.supxlabel("Frequency (MHz)")
          fig.supylabel("Magnitude (dB)")

          for idx, i in enumerate(range(start, end)):
            ax = axes_flat[idx]
            ax.set_ylim(bottom=amplYBottom, top=amplYTop, auto=False)
            subplot_title = f"Channel {channel_list[i]}"
            FFT_plots.append(
                subPlotFFTs(
                    fft_x[i],
                    fft_y[i],
                    ax,
                    subplot_title,
                    max_fours[i],
                    np.mean(noise_floor[i]),
                )
            )

          # Hide any unused subplot boxes (e.g., if running 6 channels in a 2x4 grid)
          for unused in range(cols_on_page, nrows * ncols):
            axes_flat[unused].set_visible(False)

          FFT_plt_img.append(plotToPdf(report))
          plt.close(fig)


        FFT_plots = np.asarray(FFT_plots)

        # MAKING THE ACTUAL PDF
        # SECTION ONE OF RUNS: Merged Plots
        if counter > 1:
            report.new_page()
        addRunHeader(report, str(counter))

        fig, (ax1, ax2) = plt.subplots(1, 2)
        colours = [
            "#035F94",  # Channel A
            "#89E8AF",  # Channel B
            "#ECF411",  # Channel C
            "#E20EC2",  # Channel D
            "#B98005",  # Channel E
            '#56B4E9',  # Channel F
            "#029B72",  # Channel G
            '#882255',  # Channel H
]
        for i, colour in zip(range(num_channels), colours):
            ax1.set_title("All Channels - Real Data")
            ax1.set_xlabel("Time (nS)")
            ax1.set_ylabel("Amplitude (fraction of max)")
            ax1.plot(IQ_plots[i].get_xdata(), IQ_plots[i].get_ydata(), '-', color=colour, markersize=0.5, label=f"Channel {channel_list[i]}")

            ax2.set_title("All Channels - FFT Graphs")
            ax2.set_xlabel("Frequency (MHz)")
            ax2.set_ylabel("Magnitude (dB)")
            ax2.plot(FFT_plots[i].get_xdata(), FFT_plots[i].get_ydata(), '-', color=colour, markersize=0.5, label=f"Channel {channel_list[i]}")

        ax2.legend(loc='upper left', bbox_to_anchor=(1.02, 1.0))

        tgth_plt_img = plotToPdf(report)
        insertWidePlot(report, tgth_plt_img)
        plt.close(fig)

        # SECTION TWO OF RUN: Plotting the Amplitude vs Time
        for z in range(pages_per_superplot):
            report.new_page()
            addRunHeader(report, str(counter))
            start, end = z * 8, min((z * 8) + 8, num_channels)

            insertWidePlot(report, IQ_plt_img[z])

            IQ_table_info = [
                ["Channel"] + [channel_names[i] for i in range(start, end)],
                ["Ampl I (fractional)"] + [sig(ampl_reals[i], sigfigs=sigfigs) for i in range(start, end)],
                ["Ampl Q (fractional)"] + [sig(ampl_imags[i], sigfigs=sigfigs) for i in range(start, end)]
            ]
            report.insert_table(IQ_table_info, x_offset=20, title="IQ Data", fontsize=8 if num_channels > 4 else 10)

        # SECTION THREE OF RUN: Plotting Amplitude vs Frequency
        for z in range(pages_per_superplot):
            report.new_page()
            addRunHeader(report, str(counter))
            start, end = z * 8, min((z * 8) + 8, num_channels)

            insertWidePlot(report, FFT_plt_img[z])

            max_peak_table_info = [
                ["Channel"] + [channel_names[i] for i in range(start, end)],
                ["Highest Peak"] + [str((sig(max_fours[i][0][0], sigfigs=sigfigs), sig(max_fours[i][0][1], sigfigs=sigfigs))) for i in range(start, end)],
                ["Second Highest"] + [str((sig(max_fours[i][1][0], sigfigs=sigfigs), sig(max_fours[i][1][1], sigfigs=sigfigs))) for i in range(start, end)],
                ["Third Highest"] + [str((sig(max_fours[i][2][0], sigfigs=sigfigs), sig(max_fours[i][2][1], sigfigs=sigfigs))) for i in range(start, end)],
                ["Fourth Highest"] + [str((sig(max_fours[i][3][0], sigfigs=sigfigs), sig(max_fours[i][3][1], sigfigs=sigfigs))) for i in range(start, end)]
            ]
            report.insert_table(max_peak_table_info, x_offset=0, title="Top Peaks (Frequency, Amplitude)", fontsize=6.5 if num_channels > 4 else 8)

        # SECTION FOUR OF RUNS: SUMMARY PAGE
        report.new_page()
        addRunHeader(report, str(counter))

        fft_snr = []
        for i in range(num_channels):
          fft_snr.append(toSNR(noise_floor[i][1], max_fours[i][0][1]))
        fft_snr = np.asarray(fft_snr)

        summary_info.append((max_fours[0][0][0], max_fours[0][0][1], fft_snr[0]))

        max_top = []
        for first_max in max_fours:
          max_top.append((first_max[0][0], first_max[0][1]))

        mean_a = np.mean(noise_floor[0][1])

        #Split noise floor data into tables of up to 4 channels
        for t in range(int(np.ceil(num_channels / 4))):
          nf_start, nf_end = t * 4, min((t * 4) + 4, num_channels)
          nf_table_info = [
              ["Channel"] + [channel_names[i] for i in range(nf_start, nf_end)],
              ["Maximum"],
              ["Minimum"],
              ["Mean"],
              ["Diff to " + channel_names[0]],
              ["STD"],
          ]

          for i in range(nf_start, nf_end):
            max_loc = np.argmax(noise_floor[i][1])
            min_loc = np.argmin(noise_floor[i][1])
            mean = np.mean(noise_floor[i][1])

            nf_table_info[1].append(
                str((
                    sig(noise_floor[i][0][max_loc], sigfigs=sigfigs),
                    sig(noise_floor[i][1][max_loc], sigfigs=sigfigs),
                ))
            )
            nf_table_info[2].append(
                str((
                    sig(noise_floor[i][0][min_loc], sigfigs=sigfigs),
                    sig(noise_floor[i][1][min_loc], sigfigs=sigfigs),
                ))
            )
            nf_table_info[3].append(str(sig(mean, sigfigs=sigfigs)))
            nf_table_info[4].append(str(sig(mean - mean_a, sigfigs=sigfigs)))
            nf_table_info[5].append(
                str(sig(np.std(noise_floor[i][1]), sigfigs=sigfigs))
            )

          report.insert_table(
              nf_table_info,
              x_offset=0,
              title="All Noise Floor Data" if t == 0 else None,
              fontsize=8,
          )

        snr_table_info = [
            ["Channel"] + [channel_names[i] for i in range(num_channels)],
            ["Location (Hz)"],
            ["Amplitude (dB)"],
            ["SNR (dBc)"],
        ]
        for i in range(num_channels):
          snr_table_info[1].append(str(sig(max_top[i][0], sigfigs=sigfigs)))
          snr_table_info[2].append(str(sig(max_top[i][1], sigfigs=sigfigs)))
          snr_table_info[3].append(str(sig(fft_snr[i], sigfigs=sigfigs)))

        report.insert_table(
            snr_table_info,
            x_offset=0,
            title="Top Peak Information (Based on Highest SNR)",
            fontsize=8,
        )

        strict_failed = False
        # Checking if this iteration passed SNR
        snr_bools.append(checkSNRs(fft_snr))
        if strict_mode and not snr_bools[-1]:
            log.pvpkg_log_error("SHIPTEST", "SNR test failed on iteration " + str(counter) + ". Ending test early")
            strict_failed = True


        # Checking if this iteration passed the frequency check
        freq_bools.append(checkFreq(max_fours[:,0,0]))
        if strict_mode and not freq_bools[-1]:
            log.pvpkg_log_error("SHIPTEST", "Freq test failed on iteration " + str(counter) + ". Ending test early")
            strict_failed = True

        # Checking if this iteration passed the spur check
        spur_bools.append(checkSpur(max_fours, spur_check_threshold))
        if strict_mode and not spur_bools[-1]:
            log.pvpkg_log_error("SHIPTEST", "Spur test failed on iteration " + str(counter) + ". Ending test early")
            strict_failed = True

        # Checking if this iteration passed the relative gain check
        gain_bools.append(checkGainRelative(max_fours, gain_check_threshold))
        if strict_mode and not gain_bools[-1]:
            log.pvpkg_log_error("SHIPTEST", "Relative gain test failed on iteration " + str(counter) + ". Ending test early")
            strict_failed = True

        if(strict_failed):
            break

    log.pvpkg_log_info("SHIPTEST", "Data collection complete")

    report.new_page()
    report.insert_text_large("Testing Summary")

    summary_table_info = [["Run", "SNR check", "Frequency check", "Spur check", "Gain variation check"]]
    for i, snr, freq, spur, gain in zip(range(counter), snr_bools, freq_bools, spur_bools, gain_bools):
        summary_table_info.append([str(i + 1), isPass(snr), isPass(freq), isPass(spur), isPass(gain)])

    report.insert_table(summary_table_info, x_offset=0, title="Summary Table", fontsize=9)

    os.makedirs(report.output_dir, exist_ok=True)
    log.pvpkg_log_info("SHIPTEST", "Saving PDF report to " + report.get_filename())
    report.save()

main(generate)


