import os
import json
import datetime
import time
import threading
import argparse
import can
import serial.tools.list_ports

from rich.markup import escape  
from rich.text import Text
from textual.app import App, ComposeResult
from textual.screen import ModalScreen, Screen
from textual.widgets import Header, Footer, Input, Label, OptionList, Button
from textual.widgets.option_list import Option
from textual.containers import Vertical, Horizontal
from textual.events import Key


# OpenLCB MTI Constants
MTI_INITIALIZATION_COMPLETE = 0x0100
MTI_VERIFY_NODE_ID_NUMBER   = 0x0488
MTI_PRODUCER_IDENTIFIED     = 0x0544
MTI_CONSUMER_IDENTIFIED     = 0x05C4
MTI_EVENT_REPORT            = 0x05B4

JSON_FILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "openlcb_cli.json")


def parse_arbitrary_or_event(input_str: str, default_alias: int, named_ids_map: dict) -> can.Message:
    """Parses user string into either an arbitrary 29-bit CAN frame or an OpenLCB Event Report."""
    cleaned = input_str.strip()
    
    if ":" in cleaned:
        parts = cleaned.split(":", 1)
        id_or_alias = parts[0].strip()
        data_part = parts[1].strip()
        
        if id_or_alias in named_ids_map:
            id_part = str(named_ids_map[id_or_alias])
        else:
            id_part = id_or_alias
        
        base_id = 16 if id_part.lower().startswith("0x") else 10
        arb_id = int(id_part, base_id)
        
        if not (0 <= arb_id <= 0x1FFFFFFF):
            raise ValueError("Arbitration ID out of bounds for 29-bit CAN.")
            
        hex_cleaned = data_part.replace(" ", "").replace(",", "").replace("-", "")
        if hex_cleaned.lower().startswith("0x"):
            hex_cleaned = hex_cleaned[2:]
            
        if len(hex_cleaned) % 2 != 0:
            hex_cleaned = "0" + hex_cleaned
            
        data_bytes = list(bytes.fromhex(hex_cleaned))
        if len(data_bytes) > 8:
            raise ValueError("CAN Data payload cannot exceed 8 bytes.")
            
        return can.Message(arbitration_id=arb_id, data=data_bytes, is_extended_id=True)

    base_evt = 16 if cleaned.lower().startswith("0x") else 10
    evt_id = int(cleaned, base_evt)
    
    if not (0 <= evt_id <= 0xFFFFFFFFFFFFFFFF):
        raise ValueError("Event ID out of bounds (64-bit maximum).")
        
    arbitration_id = (0x19 << 24) | (MTI_EVENT_REPORT << 12) | (default_alias & 0x0FFF)
    data_bytes = list(evt_id.to_bytes(8, byteorder='big'))
    
    return can.Message(arbitration_id=arbitration_id, data=data_bytes, is_extended_id=True)


def format_openlcb_two_lines(msg: can.Message, direction_tag: str) -> str:
    """Decodes a CAN frame into a standardized two-line OpenLCB rich text format."""
    arb_id = msg.arbitration_id
    dlc = msg.dlc
    raw_data_hex = msg.data.hex().upper() if msg.data else ""
    
    timestamp_val = msg.timestamp if msg.timestamp else datetime.datetime.now().timestamp()
    dt_obj = datetime.datetime.fromtimestamp(timestamp_val)
    timestamp_str = dt_obj.strftime("%H:%M:%S.%f")[:-3]

    line1 = f"{direction_tag} [[#888888]][{timestamp_str}][/[#888888]] [b color(117)]CAN-ID:[/] 0x{arb_id:08X} | [b color(117)]DLC:[/] {dlc} | [b color(117)]Data:[/] {raw_data_hex}"
    
    if not msg.is_extended_id:
        line2 = " └── [b color(211)]Invalid Frame: OpenLCB requires 29-bit Extended CAN IDs.[/]"
        return f"{line1}\n{line2}"

    frame_type = (arb_id >> 24) & 0x1F
    mti = (arb_id >> 12) & 0x0FFF
    src_alias = arb_id & 0x0FFF

    if frame_type == 0x19:
        if mti == MTI_EVENT_REPORT: mti_name = "EVENT_REPORT"
        elif mti == MTI_INITIALIZATION_COMPLETE: mti_name = "INIT_COMPLETE"
        elif mti == MTI_VERIFY_NODE_ID_NUMBER: mti_name = "VERIFY_NODE"
        elif mti == MTI_PRODUCER_IDENTIFIED: mti_name = "PROD_ID"
        elif mti == MTI_CONSUMER_IDENTIFIED: mti_name = "CONS_ID"
        else: mti_name = f"MTI:0x{mti:03X}"
        
        line2 = f" └── [b color(215)]OpenLCB[/] -> [b]Alias:[/] 0x{src_alias:03X} | [b]Msg:[/] {mti_name}"
        
        if mti == MTI_EVENT_REPORT and dlc == 8:
            event_id = int.from_bytes(msg.data, byteorder='big')
            line2 += f" | [bold color(78) reverse] Event ID: 0x{event_id:016X} [/]"
    else:
        line2 = f" └── [color(209)]Arbitrary 29-bit Link/Control Frame[/] -> [b]Type:[/] 0x{frame_type:02X} | [b]Alias:[/] 0x{src_alias:03X}"

    return f"{line1}\n{line2}"


class CustomInput(Input):
    """A customized Input widget that un-focuses itself if escape is pressed."""
    BINDINGS = [("escape", "exit_textbox", "Exit Textbox")]

    def action_exit_textbox(self) -> None:
        self.screen.set_focus(None)


class CustomOptionList(OptionList):
    """An OptionList that intercepts Enter to transmit and Del to drop records immediately."""
    def on_key(self, event: Key) -> None:
        if event.key == "enter" and self.highlighted is not None:
            event.stop()
            option = self.get_option_at_index(self.highlighted)
            self.screen.transmit_library_payload(option.id)
            
        elif event.key == "delete" and self.highlighted is not None:
            event.stop()
            option = self.get_option_at_index(self.highlighted)
            self.screen.delete_library_payload(option.id)


class CustomRxOptionList(OptionList):
    """An OptionList that streams incoming traffic into selectable elements, preserving scroll layout."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rx_buffer = []
        self.auto_scroll = True

    def is_at_bottom(self) -> bool:
        """Determines if the view viewport is closely snapped near the final item."""
        return (self.max_scroll_y - self.scroll_y) <= 2

    def on_scroll(self) -> None:
        self.auto_scroll = self.is_at_bottom()
        if self.auto_scroll:
            self.flush_buffer()

    def on_blur(self) -> None:
        """Fires whenever focus leaves this log window."""
        self.flush_buffer()

    def buffered_write(self, content: str) -> None:
        """Appends options directly or drops them into a hidden queue if scroll-locked."""
        rich_text = Text.from_markup(content)
        
        if self.has_focus and not self.auto_scroll:
            self.rx_buffer.append(rich_text)
        else:
            self.add_option(Option(rich_text))
            if self.auto_scroll:
                self.action_last()
                
                
            #    self.scroll_to_end(animate=False)

    def flush_buffer(self) -> None:
        """Dumps stored contents, switches back autoscroll mechanics, and updates viewport."""
        self.auto_scroll = True
       
        if self.rx_buffer:
            for buffered_msg in self.rx_buffer:
                self.add_option(Option(buffered_msg))
            self.rx_buffer.clear()
            self.action_last()
            #self.scroll_to_end(animate=False)

    def clear(self) -> None:
        """Helper substitution matching standard clear behavior on the UI screen wrapper."""
        self.clear_options()


class AddMessageModal(ModalScreen):
    """Popup dialog container focused on parsing and packing library commands."""
    
    BINDINGS = [("escape", "handle_escape", "Back / Close")]

    CSS = """
    AddMessageModal {
        align: center middle;
        background: rgba(18, 18, 18, 0.75);
    }

    #modal-container {
        width: 64;
        height: auto;
        background: #1e1e1e;
        border: solid #b0bec5 20%;
        padding: 1 2;
    }

    #modal-title {
        background: transparent;
        color: #e3b5ff;
        text-align: left;
        text-style: bold;
        margin-bottom: 1;
    }

    #modal-container Label {
        background: transparent;
        color: #e0e0e0;
        text-align: left;
        margin-top: 1;
    }

    #modal-container Input {
        margin-bottom: 1;
        border: tall #37474f;
        background: #263238;
        color: #ffffff;
    }
    
    #modal-container Input:focus {
        border: tall #b388ff;
    }

    #modal-actions {
        margin-top: 2;
        height: auto;
        align: right middle;
    }

    #modal-actions Button {
        margin-left: 2;
        border: none;
    }
    
    #btn-cancel {
        background: #37474f;
        color: #cf6679;
    }
    
    #btn-save {
        background: #bb86fc;
        color: #121212;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-container"):
            yield Label("✨ ADD NEW QUICK MESSAGE", id="modal-title")
            yield Label("Command payload (Event ID or node:data):")
            yield CustomInput(placeholder="e.g., mytest:0102 or 0x0102030405060708", id="modal-input-cmd")
            yield Label("Message Description / Comment:")
            yield CustomInput(placeholder="e.g., Turnout 1 Left Action", id="modal-input-note")
            
            with Horizontal(id="modal-actions"):
                yield Button("Cancel", id="btn-cancel")
                yield Button("Add to Library", id="btn-save")

    def on_mount(self) -> None:
        self.query_one("#modal-input-cmd", CustomInput).focus()

    def action_handle_escape(self) -> None:
        if self.focused is not None:
            self.set_focus(None)
        else:
            self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-cancel":
            self.dismiss(None)
        elif event.button.id == "btn-save":
            self.submit()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.submit()

    def submit(self) -> None:
        cmd_widget = self.query_one("#modal-input-cmd", CustomInput)
        cmd_val = cmd_widget.value.strip()
        note_widget = self.query_one("#modal-input-note", CustomInput)
        note_val = note_widget.value.strip() or "No note attached"
        
        if not cmd_val:
            self.dismiss(None)
            return

        try:
            parse_arbitrary_or_event(cmd_val, self.app.my_alias, self.app.get_named_ids())
            self.dismiss({"command": cmd_val, "note": note_val})
        except ValueError as e:
            cmd_widget.value = f"ERR: {str(e)}"
            cmd_widget.focus()


class ConnectScreen(Screen):
    """A splash screen showing connection status before proceeding to main application dashboard."""
    
    CSS = """
    ConnectScreen {
        align: center middle;
        background: #121212;
    }
    
    #splash-card {
        width: 60;
        height: auto;
        background: #1e1e1e;
        border: tall #bb86fc;
        padding: 2 4;
        align: center middle;
    }
    
    #splash-title {
        color: #03dac6;
        text-style: bold;
        margin-bottom: 1;
        text-align: center;
        width: 100%;
        background: transparent;
    }
    
    #splash-status {
        color: #ffffff;
        text-align: center;
        margin-bottom: 2;
        width: 100%;
        background: transparent;
    }

    #port-select-list {
        width: 100%;
        height: 8;
        background: #151515;
        border: solid #37474f;
        margin-bottom: 1;
        display: none;
    }
    
    #splash-footer {
        color: #cf6679;
        text-style: italic;
        text-align: center;
        width: 100%;
        background: transparent;
    }
    """

    def __init__(self, channel: str, bitrate: int):
        super().__init__()
        self.channel = channel
        self.bitrate = bitrate
        self.connection_failed = False

    def compose(self) -> ComposeResult:
        with Vertical(id="splash-card"):
            yield Label("⚡ OPENLCB CONTROL INTERFACE", id="splash-title")
            yield Label(f"Connecting to hardware interface {self.channel}...", id="splash-status")
            yield OptionList(id="port-select-list")
            yield Label("", id="splash-footer")

    def on_mount(self) -> None:
        threading.Thread(target=self.attempt_connection, args=(self.channel,), daemon=True).start()

    def attempt_connection(self, target_port: str) -> None:
        try:
            bus = can.Bus(interface="slcan", channel=target_port, bitrate=self.bitrate)
            self.app.channel = target_port
            self.app.call_from_thread(self.app.handle_connect_success, bus)
        except Exception as e:
            self.app.call_from_thread(self.handle_connection_error, target_port, str(e))

    def handle_connection_error(self, failed_port: str, error_msg: str) -> None:
        ports = [p.device for p in serial.tools.list_ports.comports()]
        
        status_label = self.query_one("#splash-status", Label)
        port_list = self.query_one("#port-select-list", OptionList)
        footer_label = self.query_one("#splash-footer", Label)
        
        if not ports:
            self.connection_failed = True
            status_label.update(f"[bold #cf6679]FAILED:[/] Could not open {failed_port}.\nNo alternative serial ports found on system.")
            footer_label.update("Press ENTER to exit application")
        else:
            status_label.update(f"[bold #cf6679]ERROR:[/] Port {failed_port} unavailable.\nSelect a different interface from the list:")
            
            port_list.clear_options()
            for p in ports:
                port_list.add_option(Option(f"🔌 Connect via {p}", id=p))
                
            port_list.styles.display = "block"
            port_list.focus()
            footer_label.update("Press Enter on a port to try connecting")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option and event.option.id:
            chosen_port = str(event.option.id)
            
            self.query_one("#port-select-list", OptionList).styles.display = "none"
            self.query_one("#splash-status", Label).update(f"Connecting to alternate hardware interface {chosen_port}...")
            self.query_one("#splash-footer", Label).update("")
            
            threading.Thread(target=self.attempt_connection, args=(chosen_port,), daemon=True).start()

    def on_key(self, event: Key) -> None:
        if self.connection_failed and event.key == "enter":
            self.app.exit()


class MainDashboardScreen(Screen):
    """The master layout view containing splitting RX panels, library structures, and quick execution."""
    
    BINDINGS = [
        ("insert", "open_add_modal", "Add Library Entry"),
        ("up", "history_up", "Previous Command"),
        ("down", "history_down", "Next Command"),
        ("c", "clear_ui_logs", "Clear RX Data Display"),
        ("t", "clear_tx_history", "Clear TX History"),
        ("i", "focus_input", "Focus Input Field")
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        
        with Horizontal(id="main-split-container"):
            with Vertical(id="rx-panel", classes="log-panel"):
                yield Label("📥 DECODED INCOMING TRAFFIC")
                yield CustomRxOptionList(id="rx_log")
                
            with Vertical(id="tx-library-panel", classes="log-panel"):
                yield Label("📋 QUICK MESSAGE LIBRARY")
                yield Label("💡 Press Insert to Add | Enter to Transmit | Del to Erase", classes="sub-heading")
                yield CustomOptionList(id="msg_list")
                
                yield Label("⏱ RECENTLY TRANSMITTED TRAFFIC (LAST 8)", classes="sub-heading")
                yield OptionList(id="recent-list")
                
        with Vertical(id="bottom-entry-bar"):
            yield Label("⌨ QUICK TRANSMIT ENTRY")
            yield CustomInput(placeholder="Enter Event ID or id:data to transmit & press Enter", id="tx_input")
            
        yield Footer()

    def on_mount(self) -> None:
        self.rx_log = self.query_one("#rx_log", CustomRxOptionList)
        self.tx_input = self.query_one("#tx_input", CustomInput)
        
        # Fixed: Explicitly setting the item rendering heights natively in Python
        self.rx_log.item_height = 2
        
        recent_box = self.query_one("#recent-list", OptionList)
        recent_box.item_height = 2
        
        self.app.clear_hardware_buffers()
        self.refresh_library_list()
        self.refresh_recents_list()

        self.rx_log.buffered_write(f"[color(78)]Connected to {self.app.channel} ({self.app.bitrate} bps).[/] Hardware buffers flushed.\n---")
        
        self.query_one("#msg_list", CustomOptionList).focus()
        
        self.app.rx_thread = threading.Thread(target=self.app.receive_loop, daemon=True)
        self.app.rx_thread.start()

    def action_open_add_modal(self) -> None:
        def handle_modal_result(result: dict | None) -> None:
            if result:
                self.app.data_store["messages"].append(result)
                self.app.save_json_store()
                self.refresh_library_list()
        
        self.app.push_screen(AddMessageModal(), handle_modal_result)

    def refresh_library_list(self) -> None:
        try:
            opt_list = self.query_one("#msg_list", CustomOptionList)
            opt_list.clear_options()
            messages = self.app.data_store.get("messages", [])
            
            for idx, item in enumerate(messages):
                safe_note = str(item.get('note', ''))
                safe_cmd = str(item.get('command', ''))
                
                display_text = Text()
                display_text.append(f"-[ {safe_note} ]-", style="color(215)")
                display_text.append(" ──> ", style="default")
                display_text.append(safe_cmd, style="b color(231)")
                
                opt_list.add_option(Option(display_text, id=str(idx)))
        except Exception:
            pass

    def refresh_recents_list(self) -> None:
        try:
            recent_box = self.query_one("#recent-list", OptionList)
            recent_box.clear_options()
            
            for history_item in reversed(self.app.tx_history[-8:]):
                try:
                    item_str = history_item["command"]
                    item_ts = history_item["timestamp"]
                    
                    cleaned_str = item_str.replace("[[", "[").replace("]]", "]")
                    temp_msg = parse_arbitrary_or_event(cleaned_str, self.app.my_alias, self.app.get_named_ids())
                    temp_msg.timestamp = item_ts
                    
                    decoded_markup = format_openlcb_two_lines(temp_msg, "[b color(211)][TX][/]")
                    recent_box.add_option(Option(Text.from_markup(decoded_markup)))
                except Exception:
                    recent_box.add_option(Option(Text.from_markup(f"[TX Error] {escape(item_str)}")))
        except Exception:
            pass

    def transmit_library_payload(self, raw_index: str) -> None:
        try:
            idx = int(raw_index)
            messages = self.app.data_store.get("messages", [])
            target_command = messages[idx]["command"]
            self.process_and_send_frame(target_command, self.app.get_named_ids())
        except (IndexError, ValueError):
            pass

    def delete_library_payload(self, raw_index: str) -> None:
        try:
            idx = int(raw_index)
            self.app.data_store["messages"].pop(idx)
            self.app.save_json_store()
            self.refresh_library_list()
        except (IndexError, ValueError):
            pass

    def action_clear_ui_logs(self) -> None:
        if self.rx_log:
            self.rx_log.clear()

    def action_clear_tx_history(self) -> None:
        self.app.tx_history.clear()
        self.app.history_index = 0
        self.refresh_recents_list()

    def action_focus_input(self) -> None:
        if self.tx_input:
            self.tx_input.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "tx_input":
            user_input = event.value.strip()
            if not user_input:
                return
            self.tx_input.value = ""
            self.process_and_send_frame(user_input, self.app.get_named_ids())

    def process_and_send_frame(self, target_string: str, named_ids_map: dict) -> None:
        if not self.app.bus: return
        try:
            msg = parse_arbitrary_or_event(target_string, self.app.my_alias, named_ids_map)
            
            fixed_timestamp = time.time()
            msg.timestamp = fixed_timestamp
            
            self.app.tx_history.append({"command": target_string, "timestamp": fixed_timestamp})
            
            if len(self.app.tx_history) > 100:
                self.app.tx_history = self.app.tx_history[-100:]
                
            self.app.history_index = len(self.app.tx_history)
            
            self.app.bus.send(msg)
            self.refresh_recents_list()
            
        except ValueError as e:
            if self.rx_log:
                self.rx_log.buffered_write(f"[b color(211)][ERROR][/] Processing failed: {str(e)}")
        except can.CanError as e:
            if self.rx_log:
                self.rx_log.buffered_write(f"[b color(211)][FAIL][/] Hardware Transmission failed: {e}")

    def action_history_up(self) -> None:
        if self.tx_input and self.app.tx_history and self.app.history_index > 0:
            self.app.history_index -= 1
            self.tx_input.value = self.app.tx_history[self.app.history_index]["command"]
            self.tx_input.cursor_position = len(self.tx_input.value)

    def action_history_down(self) -> None:
        if self.tx_input and self.app.tx_history:
            if self.app.history_index < len(self.app.tx_history) - 1:
                self.app.history_index += 1
                self.tx_input.value = self.app.tx_history[self.app.history_index]["command"]
                self.tx_input.cursor_position = len(self.tx_input.value)
            else:
                self.app.history_index = len(self.app.tx_history)
                self.tx_input.value = ""

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        """Fires whenever an item within the RX panel or library lists gets focused/selected."""
        if event.option_list.id == "rx_log" and event.option:
            # Accessible hook to run logic when individual incoming lines are clicked or picked.
            pass


class OpenLcbSplitApp(App):
    """An event-driven Textual TUI balancing RX traffic visualization and a clean Material theme UI."""
    
    CSS = """
    Screen {
        background: #121212;
    }
    
    #main-split-container {
        height: 1fr;
        width: 100%;
    }
    
    .log-panel {
        width: 1fr;
        height: 100%;
        margin: 1;
        background: #1e1e1e;
    }
    
    #rx-panel {
        border: solid #03dac6 20%;
    }
    
    #tx-library-panel {
        border: solid #bb86fc 20%;
    }
    
    Label {
        background: #242424;
        color: #e0e0e0;
        text-align: center;
        width: 100%;
        text-style: bold;
        padding: 0 1;
    }

    #rx-panel Label {
        color: #03dac6;
    }

    #tx-library-panel Label {
        color: #bb86fc;
    }

    .sub-heading {
        background: #1a1a1a;
        color: #888888;
        text-style: italic;
        padding: 0 1;
        margin-top: 1;
    }

    CustomOptionList, CustomRxOptionList {
        height: 1fr;
        border: solid #2c2c2c;
        background: #151515;
    }

    #recent-list {
        height: 1.2fr;
        border: dashed #cf6679 20%;
        background: #151515;
    }

    #bottom-entry-bar {
        dock: bottom;
        margin: 0 1 1 1;
        height: auto;
        background: #1e1e1e;
        border: solid #37474f;
    }

    #bottom-entry-bar Label {
        color: #b388ff;
        background: #242424;
    }
    
    #tx_input {
        background: #263238;
        color: #ffffff;
        border: tall #37474f;
    }

    #tx_input:focus {
        border: tall #b388ff;
    }
    """
    
    BINDINGS = [
        ("q", "quit", "Quit Application")
    ]

    def __init__(self, channel="COM10", bitrate=125000, my_alias=0x555):
        super().__init__()
        self.channel = channel
        self.bitrate = bitrate
        self.bus = None
        self.my_alias = my_alias
        self.stop_receiver = threading.Event()
        
        self.tx_history = []
        self.history_index = -1
        self.data_store = self.load_json_store()

    def load_json_store(self) -> dict:
        default_store = {
            "messages": [
                {"command": "mytest:01020304", "note": "Turnout 1 Left"},
                {"command": "0x0101010101010101", "note": "Mainline Block Active"}
            ],
            "named_ids": {
                "mytest": "0x195B4555",
                "nodeturnout": "0x195C4555"
            }
        }
        if os.path.exists(JSON_FILE_PATH):
            try:
                with open(JSON_FILE_PATH, "r") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and "messages" in data and "named_ids" in data:
                        return data
            except Exception:
                pass
        return default_store

    def save_json_store(self) -> None:
        try:
            with open(JSON_FILE_PATH, "w") as f:
                json.dump(self.data_store, f, indent=4)
        except Exception:
            pass

    def get_named_ids(self) -> dict:
        return self.data_store.get("named_ids", {})

    def on_mount(self) -> None:
        self.push_screen(ConnectScreen(self.channel, self.bitrate))

    def handle_connect_success(self, active_bus: can.Bus) -> None:
        self.bus = active_bus
        self.switch_screen(MainDashboardScreen())

    def clear_hardware_buffers(self) -> None:
        try:
            if self.bus:
                self.bus.flush_tx_buffer()
                if hasattr(self.bus, "serial_port") and self.bus.serial_port:
                    self.bus.serial_port.reset_input_buffer()
                    self.bus.serial_port.reset_output_buffer()
        except Exception:
            pass

    def receive_loop(self) -> None:
        while not self.stop_receiver.is_set():
            try:
                if self.bus:
                    msg = self.bus.recv(timeout=0.2)
                    if msg is not None:
                        self.call_from_thread(self.decode_and_log_rx, msg)
            except Exception:
                pass

    def decode_and_log_rx(self, msg: can.Message) -> None:
        if isinstance(self.screen, MainDashboardScreen) and hasattr(self.screen, "rx_log"):
            formatted_text = format_openlcb_two_lines(msg, "[b color(78)][RX][/]")
            self.screen.rx_log.buffered_write(formatted_text)

    def on_unmount(self) -> None:
        self.stop_receiver.set()
        if hasattr(self, "rx_thread") and self.rx_thread.is_alive():
            self.rx_thread.join(timeout=1.0)


def main():
    parser = argparse.ArgumentParser(description="OpenLCB slcan Analyzer and Dashboard Control Panel Node.")
    parser.add_argument("-p", "--port", type=str, default="COM10", help="Target serial adapter port interface (Default: COM10)")
    parser.add_argument("-b", "--bitrate", type=int, default=125000, help="Target connection bus rate in bps (Default: 125000)")
    args = parser.parse_args()

    try:
        app = OpenLcbSplitApp(channel=args.port, bitrate=args.bitrate)
        app.run()
    except Exception as e:
        print(f"Error executing application instance: {e}")
    finally:
        print("\nClean exit completed.")


if __name__ == "__main__":
    main()