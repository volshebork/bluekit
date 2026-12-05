# This module runs nmap OS and service/version detection against live hosts found by get_hostnames.

import os
import shutil

from modules.common.logs import logs_dir, raw_dir, archive_previous
from modules.common.runner import run_command

# variables
ips_file = raw_dir / "ips.txt"  # produced by get_hostnames
xml_file = raw_dir / "host_details.xml"
txt_file = logs_dir / "host_details.txt"
tmp_xml = raw_dir / "host_details.xml.tmp"  # nmap writes here first; replaces xml_file only on success
tmp_txt = raw_dir / "host_details.txt.tmp"  # nmap writes here first; replaces txt_file only on success


def get_host_details(output, cancel_event):
    # confirm nmap is installed and on PATH
    if shutil.which("nmap") is None:
        output("Error: nmap not found. Install it and make sure it's on PATH.")
        return

    # confirm there are live hosts to scan
    if not ips_file.exists() or not ips_file.read_text().strip():
        output("Error: no live hosts found. Run 'Discover hosts' first.")
        return

    host_count = len(ips_file.read_text().split())
    output(f"Scanning {host_count} live hosts (top 1000 ports). This may take a few minutes...")

    # OS + service/version detection against live hosts, saved as XML and plain text (to temp files)
    # progress prints every 10s, since pressing Enter can't reach nmap inside the TUI
    # Linux uses the sudo credentials cached at startup (-n never prompts, since the TUI can't show a prompt)
    command = [
        "nmap", "-sV", "-O", "--stats-every", "10s", "-iL", str(ips_file),
        "-oX", str(tmp_xml), "-oN", str(tmp_txt),
    ]
    if os.name != "nt":
        command[0:0] = ["sudo", "-n"]

    try:
        # run the scan; leave previous results untouched if nmap was cancelled or failed
        returncode = run_command(command, output, cancel_event)
        if cancel_event.is_set():
            output("Cancelled. Previous results were kept.")
            return
        if returncode != 0:
            output("Error: nmap scan failed. Previous results were kept.")
            return

        # insert a blank line before each host entry and the closing summary, for readability
        # (rewritten as a new file, since on Linux the sudo-created one is owned by root)
        text = tmp_txt.read_text()
        text = text.replace("\nNmap scan report for", "\n\nNmap scan report for")
        text = text.replace("\n# Nmap done at", "\n\n# Nmap done at")
        tmp_txt.unlink()
        tmp_txt.write_text(text)

        # scan succeeded; archive previous results, then swap in the new ones
        archive_previous(txt_file, xml_file)
        tmp_xml.replace(xml_file)
        tmp_txt.replace(txt_file)
        output(f"Results saved to {logs_dir}")

    finally:
        # clean up temp files left behind by a failed or cancelled scan
        tmp_xml.unlink(missing_ok=True)
        tmp_txt.unlink(missing_ok=True)
