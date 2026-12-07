from __future__ import annotations

from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
import serial
import serial.tools.list_ports

from elm327_core import (
    AUTO_BAUD_RATES,
    COMMAND_SPECS,
    CommandResult,
    TestRunSummary,
    format_report_json,
    format_report_text,
    get_categories,
    run_diagnostic_test,
)

APP_VERSION = "1.1.0"

COLORS = {
    "background": "#edf0f2",
    "surface": "#ffffff",
    "ink": "#17212b",
    "muted": "#536273",
    "button": "#34414d",
    "button_hover": "#25313b",
    "danger": "#b83232",
    "danger_hover": "#922424",
    "green": "#a6f34b",
    "yellow": "#ffe27a",
    "red": "#ff7770",
    "neutral": "#e2e7eb",
}


def resource_path(relative_path: str) -> Path:
    """Resolve bundled PyInstaller or local workspace resource path."""
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base_dir / relative_path


class ELMTesterApp:
    """Main CustomTkinter GUI application for ELM327 diagnostics and identification."""

    def __init__(self, root: ctk.CTk):
        self.root = root
        self.root.title(f"ELM327 Tester / Identifier v{APP_VERSION}")
        self.root.geometry("480x840")
        self.root.minsize(420, 700)
        self.root.configure(fg_color=COLORS["background"])
        self._apply_window_icon()

        self.ui_queue: queue.Queue = queue.Queue()
        self.cancel_event: threading.Event | None = None
        self.group_counts: dict[str, list[int]] = {}
        self.supported_commands: list[CommandResult] = []
        self.unsupported_commands: list[CommandResult] = []
        self.last_summary: TestRunSummary | None = None
        self._is_running = False

        self.create_main_view()
        self.create_detail_view()
        self.refresh_ports()
        self.show_main_view()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(50, self.process_ui_queue)

    def _apply_window_icon(self) -> None:
        ico_path = resource_path("assets/elm327_tester.ico")
        png_path = resource_path("assets/elm327_tester.png")
        try:
            if sys.platform.startswith("win") and ico_path.exists():
                self.root.iconbitmap(default=str(ico_path))
            elif png_path.exists():
                icon_img = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, icon_img)
                self._icon_image_ref = icon_img
        except Exception:
            pass

    def create_main_view(self) -> None:
        self.main_view = ctk.CTkFrame(self.root, fg_color="transparent")
        self.main_view.place(relwidth=1, relheight=1)
        self.main_view.grid_columnconfigure(0, weight=1)
        self.main_view.grid_rowconfigure(3, weight=1)

        connection = ctk.CTkFrame(self.main_view, fg_color=COLORS["surface"], corner_radius=8)
        connection.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 4))
        connection.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(connection, text="Port COM", text_color=COLORS["ink"]).grid(
            row=0, column=0, padx=(10, 6), pady=(9, 4), sticky="w"
        )
        self.port_combobox = ctk.CTkComboBox(
            connection, values=[""], state="readonly", width=130, height=30
        )
        self.port_combobox.grid(row=0, column=1, padx=4, pady=(9, 4), sticky="ew")
        self.refresh_button = ctk.CTkButton(
            connection,
            text="Odśwież",
            command=self.refresh_ports,
            width=84,
            height=38,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
        )
        self.refresh_button.grid(
            row=0, column=2, rowspan=2, padx=(6, 10), pady=7, sticky="ns"
        )

        ctk.CTkLabel(connection, text="Baud rate", text_color=COLORS["ink"]).grid(
            row=1, column=0, padx=(10, 6), pady=(4, 9), sticky="w"
        )
        baud_options = ["Auto"] + [str(b) for b in AUTO_BAUD_RATES]
        self.baud_combobox = ctk.CTkComboBox(
            connection,
            values=baud_options,
            state="readonly",
            width=130,
            height=30,
        )
        self.baud_combobox.set("Auto")
        self.baud_combobox.grid(row=1, column=1, padx=4, pady=(4, 9), sticky="ew")

        actions = ctk.CTkFrame(self.main_view, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 4))
        actions.grid_columnconfigure(0, weight=3)
        actions.grid_columnconfigure(1, weight=2)

        self.btn_test = ctk.CTkButton(
            actions,
            text="Testuj ELM327",
            command=self.start_test,
            height=42,
            corner_radius=7,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.btn_test.grid(row=0, column=0, sticky="ew", padx=(0, 3))

        self.btn_cancel = ctk.CTkButton(
            actions,
            text="Przerwij test",
            command=self.cancel_test,
            height=42,
            corner_radius=7,
            fg_color=COLORS["danger"],
            hover_color=COLORS["danger_hover"],
            font=ctk.CTkFont(size=14, weight="bold"),
            state="disabled",
        )
        self.btn_cancel.grid(row=0, column=1, sticky="ew", padx=(3, 0))

        progress_card = ctk.CTkFrame(self.main_view, fg_color=COLORS["surface"], corner_radius=8)
        progress_card.grid(row=2, column=0, sticky="ew", padx=6, pady=(0, 4))
        progress_card.grid_columnconfigure(0, weight=1)

        self.progress_var = tk.StringVar(value="Gotowy do testu")
        ctk.CTkLabel(
            progress_card,
            textvariable=self.progress_var,
            text_color=COLORS["muted"],
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=10, pady=(5, 2))
        self.progress_bar = ctk.CTkProgressBar(progress_card, height=8)
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 7))

        results = ctk.CTkFrame(self.main_view, fg_color=COLORS["surface"], corner_radius=8)
        results.grid(row=3, column=0, sticky="nsew", padx=6, pady=4)
        results.grid_columnconfigure(0, weight=1)
        results.grid_rowconfigure(3, weight=1)

        self.version_label = ctk.CTkLabel(
            results,
            text="Adapter zgłasza: Oczekiwanie na test...",
            text_color="#c62828",
            font=ctk.CTkFont(size=14, weight="bold"),
            wraplength=430,
        )
        self.version_label.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))

        self.verdict_badge = ctk.CTkLabel(
            results,
            text="Werdykt: Oczekiwanie na test",
            text_color=COLORS["ink"],
            fg_color=COLORS["neutral"],
            corner_radius=6,
            height=28,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.verdict_badge.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))

        self.verdict_reason_label = ctk.CTkLabel(
            results,
            text="",
            text_color=COLORS["muted"],
            font=ctk.CTkFont(size=11),
            wraplength=430,
        )
        self.verdict_reason_label.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 6))

        self.results_frame = ctk.CTkScrollableFrame(
            results,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color="#b8c0c8",
        )
        self.results_frame.grid(row=3, column=0, sticky="nsew", padx=4, pady=(0, 4))
        for column, weight in enumerate((3, 2, 2)):
            self.results_frame.grid_columnconfigure(column, weight=weight)
        for column, text in enumerate(
            ("Grupa komend", "Obsługiwane", "Nieobsługiwane")
        ):
            ctk.CTkLabel(
                self.results_frame,
                text=text,
                text_color=COLORS["ink"],
                font=ctk.CTkFont(size=11, weight="bold"),
                anchor="w" if column == 0 else "center",
            ).grid(row=0, column=column, sticky="ew", padx=2, pady=(1, 4))

        self.result_rows: dict[str, list[ctk.CTkLabel]] = {}
        for row_index, category in enumerate(get_categories(), start=1):
            self.create_result_row(category, row_index)

        summary = ctk.CTkFrame(self.main_view, fg_color=COLORS["surface"], corner_radius=8)
        summary.grid(row=4, column=0, sticky="ew", padx=6, pady=4)
        summary.grid_columnconfigure((0, 1), weight=1)

        self.total_var = tk.StringVar(value=f"Komendy AT: {len(COMMAND_SPECS)}")
        self.supported_var = tk.StringVar(value="Obsługiwane: —")
        self.unsupported_var = tk.StringVar(value="Nieobsługiwane: —")
        self.detected_var = tk.StringVar(value="Wykryta wersja ELM: —")
        self.baud_info_var = tk.StringVar(value="Baud rate: —")
        self.duration_var = tk.StringVar(value="Czas testu: —")

        summary_vars = (
            (self.total_var, 0, 0),
            (self.detected_var, 0, 1),
            (self.supported_var, 1, 0),
            (self.baud_info_var, 1, 1),
            (self.unsupported_var, 2, 0),
            (self.duration_var, 2, 1),
        )
        for variable, row, col in summary_vars:
            ctk.CTkLabel(
                summary,
                textvariable=variable,
                text_color=COLORS["ink"],
                font=ctk.CTkFont(size=11),
                anchor="w",
            ).grid(row=row, column=col, sticky="w", padx=10, pady=2)

        self.detailed_button = ctk.CTkButton(
            self.main_view,
            text="Szczegółowy raport",
            command=self.show_detail_view,
            height=42,
            corner_radius=7,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.detailed_button.grid(row=5, column=0, sticky="ew", padx=6, pady=(4, 6))

    def create_result_row(self, category: str, row_index: int) -> None:
        cells = []
        for column, text in enumerate((category, "—", "—")):
            cell = ctk.CTkLabel(
                self.results_frame,
                text=text,
                text_color=COLORS["ink"],
                fg_color=COLORS["neutral"],
                corner_radius=3,
                height=30,
                anchor="w" if column == 0 else "center",
            )
            cell.grid(
                row=row_index,
                column=column,
                sticky="ew",
                padx=(0, 2) if column < 2 else (0, 0),
                pady=1,
            )
            cells.append(cell)
        self.result_rows[category] = cells

    def create_detail_view(self) -> None:
        self.detail_view = ctk.CTkFrame(self.root, fg_color=COLORS["background"])
        self.detail_view.place(relwidth=1, relheight=1)
        self.detail_view.grid_columnconfigure((0, 1), weight=1, uniform="report")
        self.detail_view.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            self.detail_view,
            text="Szczegółowy raport",
            text_color=COLORS["ink"],
            font=ctk.CTkFont(size=18, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(10, 4))

        self.detail_summary_var = tk.StringVar(
            value="Uruchom test adaptera, aby zobaczyć pełne podsumowanie identyfikacji."
        )
        detail_banner = ctk.CTkFrame(self.detail_view, fg_color=COLORS["surface"], corner_radius=6)
        detail_banner.grid(row=1, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 4))
        detail_banner.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            detail_banner,
            textvariable=self.detail_summary_var,
            text_color=COLORS["ink"],
            font=ctk.CTkFont(size=11),
            justify="left",
            anchor="w",
            wraplength=440,
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        for column, (title, color) in enumerate(
            (("Obsługiwane komendy", "#267a27"), ("Nieobsługiwane komendy", "#bf3535"))
        ):
            panel = ctk.CTkFrame(
                self.detail_view, fg_color=COLORS["surface"], corner_radius=6
            )
            panel.grid(row=2, column=column, sticky="nsew", padx=4, pady=4)
            panel.grid_rowconfigure(1, weight=1)
            panel.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                panel,
                text=title,
                text_color=color,
                font=ctk.CTkFont(size=12, weight="bold"),
                anchor="w",
            ).grid(row=0, column=0, sticky="ew", padx=6, pady=(7, 4))
            report = ctk.CTkTextbox(
                panel,
                wrap="none",
                font=ctk.CTkFont(family="Segoe UI", size=12),
                fg_color="#ffffff",
                text_color=COLORS["ink"],
                corner_radius=4,
                activate_scrollbars=True,
            )
            report.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 5))
            report._textbox.configure(wrap="none")
            report.configure(state="disabled")
            horizontal_scrollbar = ctk.CTkScrollbar(
                panel,
                orientation="horizontal",
                command=report._textbox.xview,
                height=14,
            )
            horizontal_scrollbar.grid(
                row=2, column=0, sticky="ew", padx=4, pady=(0, 5)
            )
            report._textbox.configure(xscrollcommand=horizontal_scrollbar.set)
            if column == 0:
                self.supported_report = report
            else:
                self.unsupported_report = report

        footer = ctk.CTkFrame(self.detail_view, fg_color="transparent")
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", padx=6, pady=6)
        footer.grid_columnconfigure((0, 1, 2), weight=1)

        self.export_txt_button = ctk.CTkButton(
            footer,
            text="Eksportuj TXT",
            command=lambda: self.export_report("txt"),
            height=40,
            corner_radius=7,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
        )
        self.export_txt_button.grid(row=0, column=0, sticky="ew", padx=(0, 3))

        self.export_json_button = ctk.CTkButton(
            footer,
            text="Eksportuj JSON",
            command=lambda: self.export_report("json"),
            height=40,
            corner_radius=7,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
        )
        self.export_json_button.grid(row=0, column=1, sticky="ew", padx=3)

        self.back_button = ctk.CTkButton(
            footer,
            text="Powrót do testu",
            command=self.show_main_view,
            height=40,
            corner_radius=7,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.back_button.grid(row=0, column=2, sticky="ew", padx=(3, 0))

    def show_main_view(self) -> None:
        self.main_view.tkraise()

    def show_detail_view(self) -> None:
        self.detail_view.tkraise()

    def process_ui_queue(self) -> None:
        while True:
            try:
                callback, args = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            callback(*args)
        self.root.after(50, self.process_ui_queue)

    def post_to_ui(self, callback, *args) -> None:
        self.ui_queue.put((callback, args))

    def refresh_ports(self) -> None:
        ports = [port.device for port in serial.tools.list_ports.comports()]
        self.port_combobox.configure(values=ports or [""])
        self.port_combobox.set(ports[0] if ports else "")

    def clear_report(self) -> None:
        self.supported_commands.clear()
        self.unsupported_commands.clear()
        self.last_summary = None
        self.version_label.configure(text="Adapter zgłasza: Testowanie...")
        self.verdict_badge.configure(
            text="Werdykt: Trwa analiza...",
            fg_color=COLORS["neutral"],
        )
        self.verdict_reason_label.configure(text="")
        self.progress_bar.set(0.0)
        self.progress_var.set("Inicjalizacja połączenia...")
        self.total_var.set(f"Komendy AT: {len(COMMAND_SPECS)}")
        self.supported_var.set("Obsługiwane: 0")
        self.unsupported_var.set("Nieobsługiwane: 0")
        self.detected_var.set("Wykryta wersja ELM: —")
        self.baud_info_var.set("Baud rate: —")
        self.duration_var.set("Czas testu: —")
        self.detail_summary_var.set("Trwa testowanie adaptera...")
        self.export_txt_button.configure(state="disabled")
        self.export_json_button.configure(state="disabled")

        for category, (name, supported, unsupported) in self.result_rows.items():
            self.group_counts[category] = [0, 0]
            supported.configure(text="0")
            unsupported.configure(text="0")
            for cell in (name, supported, unsupported):
                cell.configure(fg_color=COLORS["neutral"])

        for textbox in (self.supported_report, self.unsupported_report):
            textbox.configure(state="normal")
            textbox.delete("1.0", "end")
            textbox.configure(state="disabled")

    def on_baud_detected(self, baud: int, auto: bool) -> None:
        suffix = " (Auto)" if auto else ""
        self.baud_info_var.set(f"Baud rate: {baud}{suffix}")
        self.progress_var.set(f"Połączono ({baud} bps), resetowanie adaptera...")

    def set_reported_version(self, version: str) -> None:
        self.version_label.configure(text=f"Adapter zgłasza: {version or 'Brak odpowiedzi'}")

    def on_progress(self, index: int, total: int, command: str) -> None:
        self.progress_bar.set(index / total if total else 0.0)
        self.progress_var.set(f"Testowanie {index}/{total}: {command}")

    def record_command_result(self, result: CommandResult) -> None:
        counts = self.group_counts[result.category]
        if result.supported:
            counts[0] += 1
            self.supported_commands.append(result)
            textbox = self.supported_report
            report_line = (
                f"[{result.version}] {result.category}: {result.command} -> "
                f"{result.clean_response} ({result.reason})\n"
            )
        else:
            counts[1] += 1
            self.unsupported_commands.append(result)
            textbox = self.unsupported_report
            opt = " [opcjonalna]" if not result.required_for_version else ""
            report_line = (
                f"[{result.version}]{opt} {result.category}: {result.command} -> "
                f"{result.reason}\n"
            )

        textbox.configure(state="normal")
        textbox.insert("end", report_line)
        textbox.configure(state="disabled")

        name_label, supported_label, unsupported_label = self.result_rows[result.category]
        supported_label.configure(text=str(counts[0]))
        unsupported_label.configure(text=str(counts[1]))
        if counts[0] and counts[1]:
            row_color = COLORS["yellow"]
        elif counts[0]:
            row_color = COLORS["green"]
        else:
            row_color = COLORS["red"]
        for cell in (name_label, supported_label, unsupported_label):
            cell.configure(fg_color=row_color)

        self.supported_var.set(f"Obsługiwane: {len(self.supported_commands)}")
        self.unsupported_var.set(f"Nieobsługiwane: {len(self.unsupported_commands)}")

    def finish_test(self, summary: TestRunSummary | None, error_msg: str | None = None) -> None:
        self._is_running = False
        self.btn_test.configure(state="normal")
        self.btn_cancel.configure(state="disabled")

        if error_msg:
            self.progress_var.set("Błąd połączenia")
            self.verdict_badge.configure(
                text="Werdykt: Błąd połączenia",
                fg_color=COLORS["red"],
            )
            self.verdict_reason_label.configure(text=error_msg)
            messagebox.showerror("Błąd połączenia", error_msg)
            return

        if summary is None:
            return

        self.last_summary = summary
        analysis = summary.analysis
        self.duration_var.set(f"Czas testu: {summary.elapsed_seconds:.1f} s")
        self.detected_var.set(
            f"Wykryta wersja ELM: {analysis.detected_version or 'Brak'}"
        )
        self.verdict_badge.configure(
            text=f"Werdykt: {analysis.authenticity_label}",
            fg_color=COLORS.get(analysis.badge_tone, COLORS["neutral"]),
        )
        self.verdict_reason_label.configure(text=analysis.authenticity_reason)

        if summary.cancelled:
            self.progress_var.set(
                f"Test przerwany ({analysis.supported_count + analysis.unsupported_count}"
                f"/{analysis.total_commands})"
            )
        else:
            self.progress_bar.set(1.0)
            self.progress_var.set(
                f"Zakończono: {analysis.supported_count}/{analysis.total_commands} "
                f"({analysis.coverage_percent:.0f}%)"
            )

        baud_display = (
            f"{summary.baud_rate}{' (Auto)' if summary.auto_baud else ''}"
            if summary.baud_rate
            else "—"
        )
        self.detail_summary_var.set(
            f"Port: {summary.port} | Baud: {baud_display} | "
            f"ATI: {analysis.declared_raw} | "
            f"Zgodność: {analysis.detected_version or 'Brak'} | "
            f"Werdykt: {analysis.authenticity_label}\n"
            f"{analysis.authenticity_reason}"
        )
        self.export_txt_button.configure(state="normal")
        self.export_json_button.configure(state="normal")

    def export_report(self, fmt: str) -> None:
        if self.last_summary is None:
            return
        if fmt == "json":
            default_ext = ".json"
            filetypes = [("Plik JSON", "*.json"), ("Wszystkie pliki", "*.*")]
            content = format_report_json(self.last_summary)
        else:
            default_ext = ".txt"
            filetypes = [("Plik tekstowy", "*.txt"), ("Wszystkie pliki", "*.*")]
            content = format_report_text(self.last_summary)

        path = filedialog.asksaveasfilename(
            title="Zapisz raport ELM327",
            defaultextension=default_ext,
            initialfile=f"elm327_raport{default_ext}",
            filetypes=filetypes,
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            messagebox.showinfo("Eksport", f"Raport zapisano w:\n{path}")
        except OSError as exc:
            messagebox.showerror("Błąd zapisu", f"Nie udało się zapisać pliku:\n{exc}")

    def _worker_thread(self, port: str, baud_setting: str, cancel_event: threading.Event) -> None:
        try:
            summary = run_diagnostic_test(
                port=port,
                baud_setting=baud_setting,
                serial_factory=serial.Serial,
                cancel_event=cancel_event,
                on_baud_detected=lambda b, auto: self.post_to_ui(self.on_baud_detected, b, auto),
                on_version=lambda ver: self.post_to_ui(self.set_reported_version, ver),
                on_progress=lambda idx, tot, cmd: self.post_to_ui(self.on_progress, idx, tot, cmd),
                on_result=lambda res: self.post_to_ui(self.record_command_result, res),
            )
            self.post_to_ui(self.finish_test, summary, None)
        except (serial.SerialException, OSError, ConnectionError) as error:
            self.post_to_ui(
                self.finish_test,
                None,
                f"Wystąpił problem podczas testowania portu {port}:\n{error}",
            )
        except Exception as error:
            self.post_to_ui(
                self.finish_test,
                None,
                f"Nieoczekiwany błąd podczas testu portu {port}:\n{error}",
            )

    def start_test(self) -> None:
        if self._is_running:
            return
        port = self.port_combobox.get()
        if not port:
            messagebox.showerror("Błąd", "Nie wybrano portu COM.")
            return

        baud_setting = self.baud_combobox.get().strip()
        if baud_setting.lower() != "auto":
            try:
                int(baud_setting)
            except ValueError:
                messagebox.showerror("Błąd", "Nieprawidłowa prędkość transmisji.")
                return

        self.clear_report()
        self._is_running = True
        self.cancel_event = threading.Event()
        self.btn_test.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        if baud_setting.lower() == "auto":
            self.progress_var.set("Wykrywanie prędkości transmisji (Auto)...")

        threading.Thread(
            target=self._worker_thread,
            args=(port, baud_setting, self.cancel_event),
            daemon=True,
        ).start()

    def cancel_test(self) -> None:
        if self.cancel_event and not self.cancel_event.is_set():
            self.cancel_event.set()
            self.btn_cancel.configure(state="disabled")
            self.progress_var.set("Przerywanie testu po bieżącej komendzie...")

    def on_close(self) -> None:
        if self.cancel_event:
            self.cancel_event.set()
        self.root.destroy()


if __name__ == "__main__":
    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    app = ELMTesterApp(root)
    root.mainloop()
