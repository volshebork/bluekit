# Bluekit: Textual TUI entry point.

import os
import subprocess
import sys
import threading
from pathlib import Path

from modules.common.ensure_dependencies import ensure_venv, ensure_dependencies

ensure_venv()  # Linux: relaunches under .venv if not already in it
ensure_dependencies()  # must run before importing third-party packages below

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, ContentSwitcher, Footer, Header, Input, Label, Log, Tree

from modules.common.logs import logs_dir, history_dir
from modules.nmap.get_hostnames import get_hostnames
from modules.nmap.get_host_details import get_host_details


class Bluekit(App):
    TITLE = "Bluekit"

    CSS = """
    #menu { width: 28; border-right: solid $primary; }
    #main { padding: 0 1; }
    #forms { height: auto; }
    .form { height: auto; padding: 1 0; }
    #buttons { height: auto; margin-bottom: 1; }
    #buttons Button { margin-right: 2; }
    #output { height: 1fr; border: solid $secondary; }
    """

    BINDINGS = [
        ("r", "run", "Run"),
        ("c", "cancel", "Cancel"),
        ("q", "quit", "Quit"),
        # priority so it quits even while the input field is focused
        Binding("ctrl+c", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        # set by Cancel or Quit; the running scan checks it and stops nmap
        self.cancel_event = threading.Event()
        self.running = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal():
            yield self.build_menu()
            with Vertical(id="main"):
                # one form per tool; the menu selection decides which one shows
                with ContentSwitcher(id="forms", initial="discover"):
                    with Vertical(id="discover", classes="form"):
                        yield Label("Target IP(s) or CIDR range(s), separated by spaces")
                        yield Input(placeholder="192.168.1.0/24", id="targets")
                    with Vertical(id="details", classes="form"):
                        yield Label("Scans the live hosts from the last ping sweep (top 1000 ports).")
                    with Vertical(id="logs", classes="form"):
                        yield Label("Select a log in the menu to view it.", id="log-name")
                with Horizontal(id="buttons"):
                    yield Button("Run", id="run", variant="success")
                    yield Button("Cancel", id="cancel")
                yield Log(id="output")
        yield Footer()

    def build_menu(self):
        # sidebar menu; each leaf's data is the id of the form it shows
        tree = Tree("Bluekit", id="menu")
        tree.show_root = False
        tree.root.expand()
        nmap = tree.root.add("Network enumeration", expand=True)
        nmap.add_leaf("Discover hosts", data="discover")
        nmap.add_leaf("Host details", data="details")
        self.logs_node = tree.root.add("Logs", data="logs")
        self.refresh_logs()
        return tree

    def refresh_logs(self):
        # rebuild the Logs menu from the human-readable files on disk
        self.logs_node.remove_children()

        latest = self.logs_node.add("Latest", data="logs", expand=True)
        for file in sorted(logs_dir.glob("*.txt")):
            latest.add_leaf(file.name, data=file)

        # newest first, so the most recent history is at the top
        history = self.logs_node.add("History", data="logs")
        files = sorted(history_dir.glob("*.txt"), key=lambda f: f.stat().st_mtime, reverse=True)
        for file in files:
            history.add_leaf(file.name, data=file)

    def on_mount(self):
        # Linux: refresh the cached sudo credentials every 4 minutes so they don't expire mid-session
        if os.name != "nt":
            self.set_interval(240, self.refresh_sudo)

    def refresh_sudo(self):
        subprocess.run(["sudo", "-n", "-v"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def on_tree_node_expanded(self, event: Tree.NodeExpanded):
        # pick up logs written since the menu was last built
        if event.node is self.logs_node:
            self.refresh_logs()

    def on_tree_node_selected(self, event: Tree.NodeSelected):
        data = event.node.data

        # log files show in the output pane; everything else switches the form
        if isinstance(data, Path):
            self.show_log(data)
        elif data:
            self.query_one("#forms", ContentSwitcher).current = data

    def show_log(self, file):
        # don't clear the output pane while a scan is still writing to it
        if self.running:
            self.query_one("#output", Log).write_line("A scan is running. View logs after it finishes.")
            return

        self.query_one("#forms", ContentSwitcher).current = "logs"
        self.query_one("#log-name", Label).update(f"Viewing: {file.relative_to(logs_dir)}")

        log = self.query_one("#output", Log)
        log.clear()
        if not file.exists():
            log.write_line(f"Error: {file.name} no longer exists.")
            return
        # the Log widget drops empty lines, so blank lines are written as a single space
        log.write_lines(line or " " for line in file.read_text().splitlines())
        log.scroll_home(animate=False)

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "run":
            self.action_run()
        elif event.button.id == "cancel":
            self.action_cancel()

    def action_run(self):
        log = self.query_one("#output", Log)

        # one scan at a time
        if self.running:
            log.write_line("A scan is already running. Cancel it first.")
            return

        tool = self.query_one("#forms", ContentSwitcher).current
        if tool == "logs":
            log.write_line("Select a tool in the menu to run it.")
            return

        targets = self.query_one("#targets", Input).value.split()

        # output from the scan thread has to be handed back to the UI thread
        # (the Log widget drops empty lines, so blank lines are written as a single space)
        def output(line):
            self.call_from_thread(log.write_line, line or " ")

        log.write_line(" ")
        self.cancel_event.clear()
        self.running = True
        self.run_tool(tool, targets, output)

    @work(thread=True, exit_on_error=False)
    def run_tool(self, tool, targets, output):
        # runs in a background thread so the TUI stays responsive during a scan
        try:
            if tool == "discover":
                get_hostnames(targets, output, self.cancel_event)
            elif tool == "details":
                get_host_details(output, self.cancel_event)
        except Exception as error:
            output(f"Error: {error}")
        finally:
            self.running = False
            # show any new logs in the menu
            self.call_from_thread(self.refresh_logs)

    def action_cancel(self):
        if self.running:
            self.cancel_event.set()
            self.query_one("#output", Log).write_line("Cancelling...")

    def action_quit(self):
        # stop any running scan before exiting
        self.cancel_event.set()
        self.exit()


def main():
    # Linux: cache sudo credentials before the TUI takes over the screen, since sudo can't prompt inside it
    if os.name != "nt":
        if subprocess.run(["sudo", "-v"]).returncode != 0:
            print("Error: sudo authentication failed.")
            sys.exit(1)

    Bluekit().run()


if __name__ == "__main__":
    main()
