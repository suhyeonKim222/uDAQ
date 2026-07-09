#!/usr/bin/env python
import os, sys, time, json, argparse, datetime, threading, serial, csv, requests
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
        cmd_loop(msg, ser, ntry=5)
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
    for msg in commands: cmd_loop(msg, ser)
    return uid, temp

def get_next_scan_dir(prefix="run_dual_scan_"):
    i = 1
    while os.path.exists(f"{prefix}{i}"): i += 1
    scan_dir = f"{prefix}{i}"
    os.makedirs(scan_dir)
    return scan_dir

def log_event(filepath, severity, vol, disc, sub_curr, sub_tot, rates, temps, exception_msg, action):
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_line = (f"[{timestamp}] [{severity}] [V:{vol}, D:{disc}] [Subrun:{sub_curr}/{sub_tot}] "
                f"[Temp:P1={temps[0]:.1f}C, P2={temps[1]:.1f}C] "
                f"[Rates:P1={rates[0]:.2f}Hz, P2={rates[1]:.2f}Hz] | "
                f"{exception_msg} | Action: {action}\n")
    with open(filepath, "a") as f: f.write(log_line)

def update_dashboard(macro_current, macro_total, micro_current, micro_total, rates, tags, start_time, voltage, disc, status_msg="Collecting data...", is_finished=False):
    lines_to_up = 5
    fractional_macro = (macro_current - 1) + (micro_current / micro_total) if micro_total > 0 else macro_current - 1
    elapsed = time.time() - start_time
    
    if fractional_macro > 0:
        time_per_macro = elapsed / fractional_macro
        rem_macro = macro_total - fractional_macro
        eta_sec = int(rem_macro * time_per_macro)
    else: eta_sec = int(macro_total * (micro_total * SUBRUNTIME + 6))
        
    eta_str = str(datetime.timedelta(seconds=eta_sec)) if eta_sec >= 0 else "00:00:00"
    percent = min(max((fractional_macro / macro_total) * 100 if macro_total > 0 else 100, 0), 100)
    
    bar_len = 50
    filled = int(bar_len * (percent / 100))
    bar = "=" * filled + " " * (bar_len - filled)

    rate_str = f"[Live Rate] Panel 1({tags[0]}): {rates[0]:.2f} Hz, Panel 2({tags[1]}): {rates[1]:.2f} Hz"
    setting_str = f"[Settings] Voltage = {voltage} V, Discriminator = {disc}"
    micro_str = f"[Micro Step] Subrun: {micro_current:02d}/{micro_total:02d} ({status_msg})"
    macro_str = f"[Macro Scan] Step {macro_current:02d}/{macro_total:02d} | ETA: {eta_str}"
    prog_bar_str = f"[{bar}] {percent:.1f}%"

    lines = [
        f"\x1b[2K\r{setting_str}", f"\x1b[2K\r{rate_str}", f"\x1b[2K\r{micro_str}",
        f"\x1b[2K\r{macro_str}", f"\x1b[2K\r{prog_bar_str}"
    ]

    sys.__stdout__.write("\n".join(lines) + "\n")
    if not is_finished: sys.__stdout__.write(f"\x1b[{lines_to_up}A")
    sys.__stdout__.flush()
    return percent, eta_str

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-t", "--time", type=int, default=60)
    ap.add_argument("--vmin", type=int, default=1400)
    ap.add_argument("--vmax", type=int, default=1450)
    ap.add_argument("--vstep", type=int, default=10)
    ap.add_argument("--dmin", type=int, default=2000)
    ap.add_argument("--dmax", type=int, default=2300)
    ap.add_argument("--dstep", type=int, default=50)
    ap.add_argument("--max-rate", type=float, default=2000.0)
    args = ap.parse_args()

    # Suppress background library prints to protect Dashboard UI
    sys.stdout = open(os.devnull, 'w')

    scan_dir = get_next_scan_dir()
    summary_file = os.path.join(scan_dir, "scan_summary.csv")
    log_file = os.path.join(scan_dir, "event_log.txt")

    tags = [port_tag(p) for p in PORTS]
    sers = [serial.Serial(port=p, baudrate=1000000) for p in PORTS]
    for s in sers: s.reset_input_buffer(); s.reset_output_buffer()

    voltages = list(range(args.vmin, args.vmax + 1, args.vstep))
    discs = sorted(list(range(args.dmin, args.dmax + 1, args.dstep)), reverse=True)
    
    planned_total = len(voltages) * len(discs)
    safe_print(f"\nINFO: Data will be saved to [{scan_dir}]")
    safe_print(f"INFO: Total points = {planned_total}")

    send_telegram_alert(f"🚀 [Scan Started]\n- Dir: {scan_dir}\n- Total Points: {planned_total}")

    start_time = time.time()
    last_report_time = start_time
    effective_step = 0

    with open(summary_file, mode='w', newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["Voltage", "Discriminator", "Run_Dir", f"Rate_{tags[0]}", f"Rate_{tags[1]}"])
        
        for vol in voltages:
            for d_idx, disc in enumerate(discs):
                effective_step += 1
                subruns = max(1, round(args.time / SUBRUNTIME))
                rates = [0.0, 0.0]
                
                uids, temps = [], []
                for ser in sers:
                    uid, temp = setup_board(ser, vol, disc)
                    uids.append(uid); temps.append(temp)
                
                for ser in sers: cmd_loop("set_livetime_enable 1", ser)
                
                for b in range(2): cmd_loop("run 1 0 0", sers[b], ntry=5)
                time.sleep(1)
                for b in range(2): cmd_loop("stop_run", sers[b], ntry=5)
                for b in range(2): cmd_loop("dump_hits_binary", sers[b], ntry=5, decode=False)
                
                pilot_rates = [get_rate(sers[b]) for b in range(2)]
                if pilot_rates[0] > args.max_rate or pilot_rates[1] > args.max_rate:
                    safe_print(f"WARNING: Pilot rate exceeded. Skipping lower thresholds.")
                    log_event(log_file, "WARNING", vol, disc, 0, subruns, pilot_rates, temps, "Pilot rate exceeded limit.", "Skipped remaining thresholds.")
                    skipped = len(discs) - 1 - d_idx
                    effective_step += skipped
                    break

                try:
                    data = [bytearray() for _ in sers]
                    for i in range(1, subruns + 1):
                        percent, eta_str = update_dashboard(effective_step, planned_total, i, subruns, rates, tags, start_time, vol, disc, status_msg="Collecting data...")
                        
                        # --- Heartbeat Check ---
                        if time.time() - last_report_time >= REPORT_INTERVAL:
                            hb_msg = f"⏱ [Scan Heartbeat]\n- Progress: {percent:.1f}%\n- ETA: {eta_str}\n- Current: {vol}V, {disc} DAC\n- Rates: {rates[0]:.1f}Hz, {rates[1]:.1f}Hz"
                            send_telegram_alert(hb_msg)
                            last_report_time = time.time()
                        
                        def _start(b): cmd_loop("run 1 0 0", sers[b], ntry=5)
                        threads = [threading.Thread(target=_start, args=(b,)) for b in range(2)]
                        for t in threads: t.start(); t.join()
                        
                        time.sleep(SUBRUNTIME)
                        
                        def _stop(b): cmd_loop("stop_run", sers[b], ntry=50)
                        threads = [threading.Thread(target=_stop, args=(b,)) for b in range(2)]
                        for t in threads: t.start(); t.join()
                        
                        for b in range(2):
                            dump = cmd_loop("dump_hits_binary", sers[b], ntry=5, decode=False)
                            if dump: data[b] += dump
                            else: raise Exception(f"Board {b} no response")
                                
                        for b in range(2): rates[b] = get_rate(sers[b])
                        
                except Exception as e:
                    safe_print(f"ERROR: Communication error ({e}). Moving to next voltage.")
                    log_event(log_file, "ERROR", vol, disc, i, subruns, rates, temps, f"Exception: {e}", "Ports forcibly reset.")
                    send_telegram_alert(f"🚨 [Scan ERROR]\n- Voltage: {vol}V\n- Disc: {disc}\n- Exception: {e}")
                    for ser in sers:
                        try:
                            close_serial(ser); time.sleep(0.5); ser.open()
                            ser.reset_input_buffer(); ser.reset_output_buffer()
                        except: pass
                    skipped = len(discs) - 1 - d_idx
                    effective_step += skipped
                    break 
                
                for ser in sers: cmd_loop("set_livetime_enable 0", ser)

                rundir, runfile = get_next_run(scan_dir)
                for b in range(2):
                    with open(os.path.join(rundir, f"{runfile}_{tags[b]}.bin"), "wb") as f:
                        f.write(cobsDecode(bytes(data[b])))
                        
                run_info = {"voltage": vol, "disc": disc, "time": args.time}
                with open(os.path.join(rundir, f"{runfile}.json"), "w") as f: json.dump(run_info, f, indent=4)
                
                writer.writerow([vol, disc, runfile, rates[0], rates[1]])

    update_dashboard(planned_total, planned_total, subruns, subruns, rates, tags, start_time, vol, disc, status_msg="Done", is_finished=True)

    for ser in sers:
        cmd_loop("auxdac 1 0", ser)
        close_serial(ser)
    
    safe_print(f"\nSUCCESS: All data saved to [{scan_dir}] directory.\n")
    send_telegram_alert(f"✅ [Scan Completed]\n- Dir: {scan_dir}\n- Data acquisition finished successfully.")

if __name__ == "__main__":
    main()