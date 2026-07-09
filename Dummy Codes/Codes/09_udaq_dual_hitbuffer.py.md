```
#!/usr/bin/env python
"""Take hit-buffer data on TWO uDAQ-Lite boards simultaneously, so that
time-coincident events between them can be identified later.

NOTE on timing: these boards are built with NO_PPS_INPUT, so each runs a
free-running 180 MHz clock with an internal "soft PPS" once per second. The
two boards therefore share NO common clock -- there is an unknown constant
offset plus slow relative drift. Each board's .bin still decodes fine on its
own. This script only ACQUIRES (two .bin + one .json); it also records each
board's UID and the host wall-clock time of every subrun start/stop so a
later coincidence script can calibrate the offset from a delta-t peak.

Requires: pyserial
"""
import os
import sys
import time
import json
import argparse
import datetime
import threading

import serial

from udaq_decoder import cobsDecode
from udaq_comms import close_serial, cmd_loop, get_rate, get_next_run


# the two usb devices
PORTS = [
    "/dev/cu.usbserial-DU0EQPXQ",
    "/dev/cu.usbserial-DU0EQPXM",
]

# subrun duration in seconds
SUBRUNTIME = 3


# short tag for a port, e.g. "/dev/cu.usbserial-DU0EQPXG" -> "DU0EQPXG"
def port_tag(port):
    return port.split("usbserial-")[-1]


# reset + hits-mode configuration for one board; returns (uid, temperature)
def setup_board(ser, voltage, disc):
    # reset any previous settings on the udaq
    for msg in ["stop_run", "set_livetime_enable 0", "reset_schedule", "adc_reset_thresholds"]:
        if cmd_loop(msg, ser, ntry=5) is None:
            raise RuntimeError("board reset failed on {0}".format(msg))

    # the uid and temperature
    uid = cmd_loop("get_uid", ser).strip().split()
    uid = " ".join(uid[:3])
    temp = float(cmd_loop("getmon", ser).strip().split()[1])

    # initialize the adcs, set voltage, threshold, etc.
    commands = [
        "auxdac 1 {0}".format(voltage),
        "dac 1 {0}".format(disc),

        "timestamp_mode 4",
        "disc_opm 1",

        "adc_timer_delay 0 18",
        "adc_timer_delay 1 136",
        "adc_timer_delay 2 18",
        "adc_timer_delay 3 136",
        "adc_timer_delay 4 18",
        "adc_timer_delay 5 136",
        "adc_timer_delay 6 136",
        "adc_timer_delay 7 136",

        "adc_hist_enable 0",  # turn off ascii histograms

        "adc_recording_thresholds  0 0 0",  # high gain
        "adc_recording_thresholds  2 0 0",  # med gain
        "adc_recording_thresholds 12 0 0",  # low gain

        "adc_enable  0 1",  # high gain
        "adc_enable  2 1",  # med gain
        "adc_enable 12 1",  # low gain
    ]
    for msg in commands:
        if cmd_loop(msg, ser) is None:
            raise RuntimeError("board setup failed on {0}".format(msg))

    return uid, temp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-t", "--time", dest="runtime", type=int, default=10,
                    help="data acquisition time in seconds (default is 10 seconds)")
    ap.add_argument("-v", "--voltage", dest="voltage", type=int, default=1380,
                    help="voltage setting in daq units (default is 1380)")
    ap.add_argument("-d", "--disc", dest="disc", type=int, nargs="+", default=[2000],
                    help="discriminator setting(s) in daq units (default is 2000). "
                         "Give one value to apply to both boards, or two values to "
                         "set each board independently (order matches PORTS).")
    args = ap.parse_args()

    # expand the discriminator setting to one value per board
    nports = len(PORTS)
    discs = args.disc
    if len(discs) == 1:
        discs = [discs[0]] * nports
    elif len(discs) != nports:
        print("ERROR: --disc takes either 1 value or {0} values (one per board)".format(nports))
        sys.exit()

    # voltage sanity check
    if args.voltage > 1500:
        print("ERROR: voltage setting should never need to be >1500")
        sys.exit()

    # connect to both udaqs via USB
    tags = [port_tag(p) for p in PORTS]
    sers = []
    try:
        for port in PORTS:
            sers.append(serial.Serial(port=port, baudrate=1000000))
    except Exception:
        print("ERROR: are both USB cables connected?")
        for s in sers:
            s.close()
        sys.exit()
    for s in sers:
        s.reset_input_buffer()
        s.reset_output_buffer()

    # configure both boards
    uids = []
    temps = []
    for b, ser in enumerate(sers):
        uid, temp = setup_board(ser, args.voltage, discs[b])
        uids.append(uid)
        temps.append(temp)

    mydatetime = datetime.datetime.now()

    subruns = max(1, round(args.runtime / SUBRUNTIME))

    # per-board accumulators and bookkeeping
    nb = len(sers)
    data = [bytearray() for _ in range(nb)]   # raw (still cobs-framed) dumps, concatenated
    rates = [0.0 for _ in range(nb)]
    host_run_starts = [[] for _ in range(nb)]
    host_stop_times = [[] for _ in range(nb)]

    for ser in sers:
        cmd_loop("set_livetime_enable 1", ser)

    for i in range(1, subruns + 1):
        print("INFO: running subrun {0} of {1}".format(i, subruns))

        # start both boards as simultaneously as possible
        def _start(b):
            host_run_starts[b].append(time.time())
            cmd_loop("run 1 0 0", sers[b], ntry=5)

        threads = [threading.Thread(target=_start, args=(b,)) for b in range(nb)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        print("INFO: collecting data for {0} seconds...".format(SUBRUNTIME))
        time.sleep(SUBRUNTIME)

        # stop both boards (high ntry: the stop can need many retries at high rates)
        def _stop(b):
            cmd_loop("stop_run", sers[b], ntry=50)
            host_stop_times[b].append(time.time())

        threads = [threading.Thread(target=_stop, args=(b,)) for b in range(nb)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # read out both buffers SEQUENTIALLY. The readout has no coincidence
        # timing requirement (only the simultaneous `run` start above does), and
        # overlapping the two large binary dumps on a cooperative scheduler can
        # starve one board's task long enough that collect_output's silence
        # timeout fires mid-dump -- truncating the read and then writing the next
        # command into a still-transmitting board, which overruns its USART at
        # 1 Mbaud and wedges it ("INVALID COMMAND"). Serial readout avoids this.
        for b in range(nb):
            dump = cmd_loop("dump_hits_binary", sers[b], ntry=5, decode=False)
            if dump is not None:
                data[b] += dump

        # per-board trigger rate
        for b in range(nb):
            rates[b] = get_rate(sers[b])
            print("INFO: [{0}] trigger rate = {1} Hz".format(tags[b], rates[b]))

    # stop livetime and zero the voltage on both boards (safety)
    for ser in sers:
        cmd_loop("set_livetime_enable 0", ser)
    for ser in sers:
        cmd_loop("auxdac 1 0", ser)
    for ser in sers:
        close_serial(ser)

    if any(len(d) == 0 for d in data):
        print("\nERROR: at least one board produced no data, quitting...")
        return

    # determine the run number and dir path/name
    rundir, runfile = get_next_run("runs_dual")

    # write each board's binary (cobs-decoded) and assemble run info
    boards = {}
    for b in range(nb):
        binname = "{0}_{1}.bin".format(runfile, tags[b])
        with open(os.path.join(rundir, binname), "wb") as bfile:
            bfile.write(cobsDecode(bytes(data[b])))
        boards[tags[b]] = {
            "port": PORTS[b],
            "uid": uids[b],
            "temperature": temps[b],
            "voltage": args.voltage,
            "threshold": discs[b],
            "trigrate": rates[b],
            "bin_file": binname,
            "host_run_starts": host_run_starts[b],
            "host_stop_times": host_stop_times[b],
        }

    run_info = {
        "subruntime": SUBRUNTIME,
        "runtime": args.runtime,
        "subruns": subruns,
        "date": mydatetime.strftime("%Y-%m-%d"),
        "time": mydatetime.strftime("%H:%M:%S"),
        "boards": boards,
    }
    with open(os.path.join(rundir, runfile + ".json"), "w") as jfile:
        json.dump(run_info, jfile, indent=4)

    print("\n  SUCCESS: wrote data to [{0}] for boards {1}\n".format(runfile, ", ".join(tags)))


if __name__ == "__main__":
    main()
```