#!/usr/bin/env python
import os, sys, time, json, argparse, datetime, threading, serial, requests
from udaq_decoder import cobsDecode
from udaq_comms import close_serial, cmd_loop, get_rate, get_next_run

# --- Telegram Configuration ---
TELEGRAM_TOKEN = "8959501415:AAGtAgNDijABpOHBl82i63BxoFDJ6FEbQOU"
TELEGRAM_CHAT_ID = "6280067309"
REPORT_INTERVAL = 600

PORTS = ["/dev/cu.usbserial-DU0EQPXQ", "/dev/cu.usbserial-DU0EQPXM"]
SUBRUNTIME = 3

def send_telegram_alert(message):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID: return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try: requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": message}, timeout=5)
    except: pass

# --- UI Fixed Print Function ---
def safe_print(msg):
    sys.__stdout__.write("\x1b[J") # Clear dashboard area cleanly
    sys.__stdout__.write(msg + "\n")
    sys.__stdout__.flush()

def port_tag(port): return port.split("usbserial-")[-1]

def setup_board(ser, voltage, disc):
    for msg in ["stop_run", "set_livetime_enable 0", "reset_schedule", "adc_reset_thresholds"]:
        if cmd_loop(msg, ser, ntry=5) is None: raise RuntimeError(f"board reset failed on {msg}")
    uid = " ".join(cmd_loop("get_uid", ser).strip().split()[:3])
    temp = float(cmd_loop("getmon", ser).strip().split()[1])
    
    commands = [
        f"auxdac 1 {voltage}", f"dac 1 {disc}", "timestamp_mode 4", "disc_opm 1",
        "adc_timer_delay 0 18", "adc_timer_delay 1 136", "adc_timer_delay 2 18",
        "adc_timer_delay 3 136", "adc_timer_delay 4 18", "adc_timer_delay 5 136",
        "adc_timer_delay 6 136", "adc_timer_delay 7 136", "adc_hist_enable 0",
        "adc_recording_thresholds  0 0 0", "adc_recording_thresholds  2 0 0", "adc_recording_thresholds 12 0 0",
        "adc_enable  0 1", "adc_enable  2 1", "adc_enable 12 1"
    ]
    for msg in commands:
        if cmd_loop(msg, ser) is None: raise RuntimeError(f"board setup failed on {msg}")
    return uid, temp

def log_event(filepath, severity, vol, disc, sub_curr, sub_tot, rates, temps, exception_msg, action):
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_line = (f"[{timestamp}] [{severity}] [V:{vol}, D:{disc}] [Subrun:{sub_curr}/{sub_tot}] "
                f"[Temp:P1={temps[0]:.1f}C, P2={temps[1]:.1f}C] "
                f"[Rates:P1={rates[0]:.2f}Hz, P2={rates[1]:.2f}Hz] | "
                f"{exception_msg} | Action: {action}\n")
    with open(filepath, "a") as f: f.write(log_line)

def update_dashboard(current, total, rates, tags, start_time, voltage, disc, is_finished=False):
    lines_to_up = 5
    elapsed = time.time() - start_time
    if current > 0: eta_sec = int((total - current) * (elapsed / current))
    else: eta_sec = int(total * (SUBRUNTIME + 2))
    
    eta_str = str(datetime.timedelta(seconds=eta_sec))
    percent = min(max((current / total) * 100 if total > 0 else 100, 0), 100)
    bar_len = 50
    filled = int(bar_len * (percent / 100))
    bar = "=" * filled + " " * (bar_len - filled)

    lines = [
        f"\x1b[2K\rRate: {rates[0]:.2f}Hz, {rates[1]:.2f}Hz",
        f"\x1b[2K\rINFO: Panel 1({tags[0]}), Panel 2({tags[1]})",
        f"\x1b[2K\rSettings: Voltage={voltage}, Discriminator={disc}",
        f"\x1b[2K\rETA: {eta_str}, Subruns: {current:02d}/{total:02d}",
        f"\x1b[2K\r[{bar}] {percent:.1f}%"
    ]
    sys.__stdout__.write("\n".join(lines) + "\n")
    if not is_finished: sys.__stdout__.write(f"\x1b[{lines_to_up}A")
    sys.__stdout__.flush()
    return percent, eta_str

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-t", "--time", dest="runtime", type=int, default=10)
    ap.add_argument("-v", "--voltage", dest="voltage", type=int, default=1460)
    ap.add_argument("-d", "--disc", dest="disc", type=int, nargs="+", default=[1510])
    args = ap.parse_args()

    # Suppress background library prints to protect Dashboard UI
    sys.stdout = open(os.devnull, 'w')

    nports = len(PORTS)
    discs = args.disc if len(args.disc) == nports else [args.disc[0]] * nports

    tags = [port_tag(p) for p in PORTS]
    sers = [serial.Serial(port=p, baudrate=1000000) for p in PORTS]
    for s in sers: s.reset_input_buffer(); s.reset_output_buffer()

    safe_print("INFO: Configuring boards. Please wait...")
    uids, temps = [], []
    for b, ser in enumerate(sers):
        uid, temp = setup_board(ser, args.voltage, discs[b])
        uids.append(uid); temps.append(temp)

    mydatetime = datetime.datetime.now()
    subruns = max(1, round(args.runtime / SUBRUNTIME))

    nb = len(sers)
    data = [bytearray() for _ in range(nb)]
    rates = [0.0 for _ in range(nb)]
    host_run_starts = [[] for _ in range(nb)]
    host_stop_times = [[] for _ in range(nb)]

    rundir, runfile = get_next_run("runs_dual")
    os.makedirs(rundir, exist_ok=True)
    log_file = os.path.join(rundir, "event_log.txt")

    for ser in sers: cmd_loop("set_livetime_enable 1", ser)
    safe_print(f"INFO: Starting data acquisition for {subruns} subruns.\n")
    
    send_telegram_alert(f"🚀 [Run Started]\n- Dir: {rundir}\n- Vol: {args.voltage}V, Disc: {discs[0]}")
    
    start_time = time.time()
    last_report_time = start_time

    for i in range(1, subruns + 1):
        percent, eta_str = update_dashboard(i - 1, subruns, rates, tags, start_time, args.voltage, discs[0])

        # --- Heartbeat Check ---
        if time.time() - last_report_time >= REPORT_INTERVAL:
            hb_msg = f"⏱ [Run Heartbeat]\n- Progress: {percent:.1f}%\n- ETA: {eta_str}\n- Rates: {rates[0]:.1f}Hz, {rates[1]:.1f}Hz"
            send_telegram_alert(hb_msg)
            last_report_time = time.time()

        try:
            def _start(b):
                host_run_starts[b].append(time.time())
                cmd_loop("run 1 0 0", sers[b], ntry=5)
            threads = [threading.Thread(target=_start, args=(b,)) for b in range(nb)]
            for t in threads: t.start(); t.join()

            time.sleep(SUBRUNTIME)

            def _stop(b):
                cmd_loop("stop_run", sers[b], ntry=50)
                host_stop_times[b].append(time.time())
            threads = [threading.Thread(target=_stop, args=(b,)) for b in range(nb)]
            for t in threads: t.start(); t.join()

            for b in range(nb):
                dump = cmd_loop("dump_hits_binary", sers[b], ntry=5, decode=False)
                if dump is not None: data[b] += dump
                else: raise Exception(f"Board {b} no response")

            for b in range(nb): rates[b] = get_rate(sers[b])
            
        except Exception as e:
            safe_print(f"ERROR: Exception occurred: {e}")
            log_event(log_file, "ERROR", args.voltage, discs[0], i, subruns, rates, temps, f"Exception: {e}", "Aborting.")
            send_telegram_alert(f"🚨 [Run ERROR]\n- Dir: {rundir}\n- Exception: {e}")
            break

    update_dashboard(subruns, subruns, rates, tags, start_time, args.voltage, discs[0], is_finished=True)

    for ser in sers:
        cmd_loop("set_livetime_enable 0", ser)
        cmd_loop("auxdac 1 0", ser)
        close_serial(ser)

    if any(len(d) == 0 for d in data):
        safe_print("\nERROR: At least one board produced no data, quitting...")
        return

    boards = {}
    for b in range(nb):
        binname = "{0}_{1}.bin".format(runfile, tags[b])
        with open(os.path.join(rundir, binname), "wb") as bfile:
            bfile.write(cobsDecode(bytes(data[b])))
        boards[tags[b]] = {
            "port": PORTS[b], "uid": uids[b], "temperature": temps[b],
            "voltage": args.voltage, "threshold": discs[b],
            "trigrate": rates[b], "bin_file": binname,
            "host_run_starts": host_run_starts[b], "host_stop_times": host_stop_times[b],
        }

    run_info = {
        "subruntime": SUBRUNTIME, "runtime": args.runtime, "subruns": subruns,
        "date": mydatetime.strftime("%Y-%m-%d"), "time": mydatetime.strftime("%H:%M:%S"),
        "boards": boards,
    }
    with open(os.path.join(rundir, runfile + ".json"), "w") as jfile:
        json.dump(run_info, jfile, indent=4)

    safe_print(f"\nSUCCESS: Wrote data to [{runfile}] for boards {', '.join(tags)}\n")
    send_telegram_alert(f"✅ [Run Completed]\n- Dir: {rundir}\n- Data acquisition finished successfully.")

if __name__ == "__main__":
    main()