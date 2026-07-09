"""Shared serial-communication helpers for the uDAQ acquisition scripts.

Imported (not run directly) by udaq_hitbuffer.py and udaq_dual_hitbuffer.py.

Requires: pyserial
"""
import os
import glob
import time


# flush and close the serial connection
def close_serial(ser):
    ser.reset_input_buffer()
    ser.reset_output_buffer()
    ser.close()


# try the command ntry times; returns the output, or None on failure
def cmd_loop(msg, ser, ntry=3, decode=True):
    for _ in range(ntry):
        print(msg)
        ser.write((msg + "\n").encode())
        out = collect_output(ser, decode=decode)
        if decode:
            if "OK" in out:
                return out
            else:
                print(out)
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                time.sleep(0.1)
        else:
            tail = out[-4:] if len(out) >= 4 else out
            if b"OK" in tail:
                return out
            else:
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                time.sleep(0.1)
    print("ERROR: giving up")
    return None


# A method of collecting the output with an interbyte timeout.
# decode=True returns a str; decode=False returns bytes.
def collect_output(ser, decode=True):
    slept = False
    out = bytearray()
    while True:
        n = ser.in_waiting
        if n == 0:
            if slept:
                break
            time.sleep(0.1)
            slept = not slept
        else:
            out += ser.read(n)
            slept = False
    return out.decode(errors="replace") if decode else bytes(out)


# trigger rate from get_run_statistics
def get_rate(ser):
    stats = cmd_loop("get_run_statistics", ser).split()
    events = int(stats[1])
    duration = float(stats[4])
    return round(events / duration, 1)


# set the next run number and output dir
def get_next_run(runsdir="runs_hits"):
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.isdir(os.path.join(here, runsdir)):
        runs = sorted(glob.glob(os.path.join(here, runsdir, "run_*")))
        lastrun = int(os.path.basename(runs[-1]).split("run_")[-1]) if runs else 0
    else:
        lastrun = 0
    run = "run_{0}".format(str(lastrun + 1).zfill(7))
    rdir = os.path.join(here, runsdir, run)
    os.makedirs(rdir)
    return rdir, run
