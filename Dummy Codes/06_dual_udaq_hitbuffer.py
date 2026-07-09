#!/usr/bin/env python

import sys
import os
import argparse
import time
import glob
import serial
import datetime
import json
import threading
import csv
from cobs import cobs
from udaq_decoder import udaqChargestamps

# ==========================================
# 1. USB Port Configuration
# ==========================================
PORT1 = '/dev/tty.usbserial-DU0EQPXM'  # Panel 1 port
PORT2 = '/dev/tty.usbserial-DU0EQPXQ'   # Panel 2 port (update this)

# Subrun duration in seconds
subruntime = 3

# ==========================================
# 2. Communication & Decoding Functions
# ==========================================
def collect_output(serial_obj, decode=True):
    if decode:
        out = ''
    else:
        out = bytearray()
    while True:
        chunk = serial_obj.read(4096)
        if len(chunk) == 0:
            break
        if decode:
            out += chunk.decode(errors='ignore')
        else:
            out.extend(chunk)
    return out

def cobsDecode(binaryDump):
    alldata = bytearray()
    frames = binaryDump.split(b'\x00')
    for cdata in frames:
        if len(cdata) == 0:
            continue
        try:
            data = cobs.decode(cdata)
        except Exception:
            continue
        if len(data) == 5:
            continue
        try:
            if 'OK' in data.decode(errors="ignore"):
                continue
        except:
            pass
        if len(data) > 3:
            alldata.extend(data[1:-2])
    return alldata

def closeSerial(serial_obj):
    serial_obj.flushInput()
    serial_obj.flushOutput()
    serial_obj.close()

def cmdLoop(msg, serial_obj, panel_name, ntry=3, decode=True):
    for i in range(ntry):
        print(f"[{panel_name}] {msg}")
        serial_obj.write((msg+'\n').encode())
        out = collect_output(serial_obj, decode)
        if decode:
            if 'OK' in out:
                return out
            else:
                print(f"[{panel_name}] {out.strip()}")
                serial_obj.flushInput()
                serial_obj.flushOutput()
                time.sleep(0.1)
        else:
            if 'OK' in out[-4:].decode(errors="ignore"):
                return out
            else:
                serial_obj.flushInput()
                serial_obj.flushOutput()
                time.sleep(0.1)
    print(f'[{panel_name}] ERROR: giving up')
    return None

def getNextRun(runsdir):
    here = os.path.dirname(os.path.abspath(__file__))
    target_dir = os.path.join(here, runsdir)
    if os.path.exists(target_dir):
        lastrun = sorted(glob.glob(os.path.join(target_dir, 'run_*')))
        if lastrun:
            lastrun = int(lastrun[-1].split('run_')[-1])
        else:
            lastrun = 0
    else:
        lastrun = 0
    run = 'run_{0}'.format(str(lastrun+1).zfill(7))
    rdir = os.path.join(target_dir, run)
    os.makedirs(rdir, exist_ok=True)
    return rdir, run

# ==========================================
# 3. Single Panel Data Acquisition Thread
# ==========================================
def run_daq(port, panel_name, args):
    runInfo = {}
    runInfo['subruntime'] = subruntime
    runInfo['runtime'] = args.runtime

    try:
        ser = serial.Serial(port=port, baudrate=1000000, timeout=0.2)
    except Exception as e:
        print(f"[{panel_name}] ERROR: Cannot connect to {port}. Is it plugged in?")
        return

    ser.flushInput()
    ser.flushOutput()

    commands = ['stop_run', 'set_livetime_enable 0', 'reset_schedule', 'adc_reset_thresholds']
    for msg in commands:
        if cmdLoop(msg, ser, panel_name, ntry=5) is None:
            return

    uid_resp = cmdLoop('get_uid', ser, panel_name)
    if uid_resp: uid = ' '.join(uid_resp.strip().split()[:3])
    else: uid = "Unknown"
    
    temp_resp = cmdLoop('getmon', ser, panel_name)
    if temp_resp: temp = float(temp_resp.strip().split()[1])
    else: temp = 0.0

    runInfo['uid'] = uid
    runInfo['temperature'] = temp
    runInfo['voltage'] = args.voltage
    runInfo['threshold'] = args.disc

    commands = [
        f'auxdac 1 {args.voltage}',
        f'dac 1 {args.disc}',
        'timestamp_mode 4',
        'disc_opm 1',
        'adc_timer_delay 0 18', 'adc_timer_delay 1 136',
        'adc_timer_delay 2 18', 'adc_timer_delay 3 136',
        'adc_timer_delay 4 18', 'adc_timer_delay 5 136',
        'adc_timer_delay 6 136', 'adc_timer_delay 7 136',
        'adc_hist_enable 0',
        'adc_recording_thresholds  0 0 0',
        'adc_recording_thresholds  2 0 0',
        'adc_enable  0 1',
        'adc_enable  2 1'
    ]

    for msg in commands:
        if cmdLoop(msg, ser, panel_name) is None:
            return

    mydatetime = datetime.datetime.now()
    runInfo['date'] = str(mydatetime.date())
    runInfo['time'] = str(mydatetime.time().strftime("%H:%M:%S"))
    
    time_resp = cmdLoop('print_time', ser, panel_name)
    if time_resp: runInfo['udaq_time'] = time_resp.split('\n')[0]

    subruns = int(round(args.runtime/float(subruntime), 0))
    if subruns <= 0: subruns = 1
    runInfo['subruns'] = subruns

    data = []
    cmdLoop('set_livetime_enable 1', ser, panel_name)
    out = None

    for i in range(subruns):
        print(f'[{panel_name}] INFO: running subrun {i+1} of {subruns}')
        if cmdLoop('run 1 0 0', ser, panel_name, 5) is None:
            break
        print(f'[{panel_name}] INFO: collecting data for {subruntime} seconds...')
        time.sleep(subruntime)

        out = cmdLoop('stop_run', ser, panel_name, 50)
        if out is None: break

        dump = cmdLoop('dump_hits_binary', ser, panel_name, ntry=5, decode=False)
        if dump is not None:
            data.append(dump)

        stats = cmdLoop('get_run_statistics', ser, panel_name)
        if stats:
            stats_split = stats.strip().split()
            if len(stats_split) >= 5:
                events = int(stats_split[1])
                duration = float(stats_split[4])
                trigrate = round(events / duration, 1)
                print(f'[{panel_name}] INFO: trigger rate = {trigrate} Hz')
                if trigrate > 0.0: runInfo['trigrate'] = trigrate

    if out is not None:
        cmdLoop('set_livetime_enable 0', ser, panel_name)
        cmdLoop('auxdac 1 0', ser, panel_name)

    closeSerial(ser)

    if not data:
        print(f'\n[{panel_name}] ERROR: no data found, quitting...')
        return

    # Separate storage logic for panels
    runsdir_name = f'runs/{panel_name}'
    rundir, runfile = getNextRun(runsdir_name)
    
    bin_filepath = os.path.join(rundir, runfile+'.bin')
    json_filepath = os.path.join(rundir, runfile+'.json')
    csv_filepath = os.path.join(rundir, runfile+'.csv')

    # Save .bin
    with open(bin_filepath, 'wb') as bfile:
        for dump in data:
            bfile.write(cobsDecode(dump))

    # Save .json
    with open(json_filepath, 'w') as jfile:
        json.dump(runInfo, jfile, separators=(', ', ': '), indent=4)
        
    # Process and Save .csv (NO FILTERING - Keep all data to preserve index)
    try:
        raw_hits = udaqChargestamps(bin_filepath)
        with open(csv_filepath, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['Time_s', 'ADC1_High', 'ADC2_Med', 'ADC3_Low', 'CPU_Trigger'])
            for hit in raw_hits:
                writer.writerow(hit)
                
        print(f'[{panel_name}] INFO: Exported {len(raw_hits)} hits to CSV (All raw data preserved)')
    except Exception as e:
        print(f'[{panel_name}] ERROR: Failed to export CSV -> {e}')

    print(f'\n[{panel_name}] SUCCESS: wrote data to [{runfile}]\n')

# ==========================================
# 4. Main Execution Block
# ==========================================
def main():
    ap = argparse.ArgumentParser(description="Dual uDAQ HitBuffer Data Acquisition")
    ap.add_argument('-t', '--time', dest='runtime', type=int, default=12, help='data acquisition time in seconds')
    ap.add_argument('-v', '--voltage', dest='voltage', type=int, default=1380, help='voltage setting')
    ap.add_argument('-d', '--disc', dest='disc', type=int, default=2200, help='discriminator setting')
    args = ap.parse_args()

    if args.voltage > 2800:
        print('ERROR: voltage setting should never need to be > 2800')
        sys.exit()

    print("Starting dual DAQ acquisition...\n")

    t1 = threading.Thread(target=run_daq, args=(PORT1, "Panel1", args))
    t2 = threading.Thread(target=run_daq, args=(PORT2, "Panel2", args))

    t1.start()
    t2.start()

    t1.join()
    t2.join()

    print("\nAll DAQ acquisitions completed successfully.")

if __name__ == "__main__":
    main()