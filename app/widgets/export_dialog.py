from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk

from app.core.export_sizing import (
    ASPECTS,
    RESOLUTIONS,
    _even,
    _first_int,
    resolve_output_size,
)
from app.core.ffmpeg_capabilities import available_h264_encoder_options

__all__ = [
    "ASPECTS",
    "DialogExportOptions",
    "ExportSettingsDialog",
    "RESOLUTIONS",
    "_even",
    "_first_int",
    "resolve_output_size",
]


@dataclass(frozen=True)
class DialogExportOptions:
    output_path: Path
    format_name: str
    extension: str
    output_width: int | None
    output_height: int | None
    aspect_mode: str
    video_crf: int
    video_encoder: str
    video_preset: str
    target_video_bitrate_kbps: int | None
    framerate: int | None
    audio_codec: str | None
    audio_bitrate_kbps: int | None
    audio_mode: str
    loop_timeline_audio: bool


class ExportSettingsDialog(Gtk.Window):
    FORMATS = {
        "MP4": ("mp4", "mp4"),
        "WebM": ("webm", "webm"),
        "MKV": ("mkv", "mkv"),
    }
    RESOLUTIONS = RESOLUTIONS
    ASPECTS = ASPECTS
    QUALITY = {
        "High quality": 18,
        "Balanced": 23,
        "Small file": 28,
        "Custom CRF": -1,
    }
    PRESETS = ("ultrafast", "veryfast", "fast", "medium", "slow")
    FRAMERATES = {
        "Source": None,
        "24 fps": 24,
        "30 fps": 30,
        "60 fps": 60,
    }
    AUDIO_CODECS: dict[str, str | None] = {
        "Auto": None,
        "AAC": "aac",
        "Opus": "libopus",
        "MP3": "libmp3lame",
    }
    AUDIO_MODES = {
        "Mix original + timeline": "mix",
        "Timeline audio only": "replace",
        "Original audio only": "keep",
        "Mute audio": "mute",
    }

    def __init__(
        self,
        parent: Gtk.Window,
        default_output_path: Path,
        has_timeline_audio: bool,
        original_audio_enabled: bool,
        on_export: Callable[[DialogExportOptions], None],
        source_width: int = 1280,
        source_height: int = 720,
    ) -> None:
        super().__init__(title="Export Settings", transient_for=parent, modal=True)
        self.set_default_size(480, 620)
        self._output_path = default_output_path
        self._on_export = on_export

        if has_timeline_audio and original_audio_enabled:
            default_audio_label = "Mix original + timeline"
        elif has_timeline_audio:
            default_audio_label = "Timeline audio only"
        elif original_audio_enabled:
            default_audio_label = "Original audio only"
        else:
            default_audio_label = "Mute audio"

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.set_margin_top(18)
        root.set_margin_bottom(18)
        root.set_margin_start(18)
        root.set_margin_end(18)

        title = Gtk.Label(label="Export")
        title.add_css_class("title-2")
        title.set_xalign(0)

        self.output_label = Gtk.Label(label=str(self._output_path))
        self.output_label.set_wrap(True)
        self.output_label.set_xalign(0)
        output_button = Gtk.Button(label="Choose File")
        output_button.connect("clicked", self._choose_output)

        self.format_combo = self._combo(list(self.FORMATS), "MP4")
        self.format_combo.connect("changed", self._format_changed)

        self.resolution_combo = self._combo(list(self.RESOLUTIONS), "Original")
        self.resolution_combo.connect("changed", self._sizing_changed)
        self.aspect_combo = self._combo(list(self.ASPECTS), "Original")
        self.aspect_combo.connect("changed", self._sizing_changed)

        self.custom_width = Gtk.SpinButton.new_with_range(2, 7680, 2)
        self.custom_width.set_value(max(source_width, 2) if source_width > 0 else 1280)
        self.custom_width.set_sensitive(False)
        self.custom_height = Gtk.SpinButton.new_with_range(2, 4320, 2)
        self.custom_height.set_value(max(source_height, 2) if source_height > 0 else 720)
        self.custom_height.set_sensitive(False)

        self.quality_combo = self._combo(list(self.QUALITY), "Balanced")
        self.quality_combo.connect("changed", self._quality_changed)
        self.encoder_options = available_h264_encoder_options()
        self.encoder_combo = self._combo(list(self.encoder_options), "CPU H.264")
        self.preset_combo = self._combo(list(self.PRESETS), "medium")
        self.framerate_combo = self._combo(list(self.FRAMERATES), "Source")

        self.audio_mode_combo = self._combo(list(self.AUDIO_MODES), default_audio_label)
        self.audio_mode_combo.connect("changed", self._audio_mode_changed)
        self.audio_codec_combo = self._combo(list(self.AUDIO_CODECS), "Auto")
        self.audio_codec_combo.connect("changed", self._audio_codec_changed)
        self.audio_bitrate = Gtk.SpinButton.new_with_range(64, 512, 32)
        self.audio_bitrate.set_value(192)

        self.custom_crf = Gtk.SpinButton.new_with_range(0, 51, 1)
        self.custom_crf.set_value(23)
        self.custom_crf.set_sensitive(False)
        self.target_bitrate_switch = Gtk.Switch()
        self.target_bitrate_switch.set_active(False)
        self.target_bitrate_switch.connect("notify::active", self._target_bitrate_changed)
        self.target_bitrate = Gtk.SpinButton.new_with_range(256, 100_000, 256)
        self.target_bitrate.set_value(6000)
        self.target_bitrate.set_sensitive(False)

        self.loop_audio = Gtk.Switch()
        self.loop_audio.set_active(True)

        group = Adw.PreferencesGroup()
        group.add(self._row("Output file", output_button))
        group.add(self._row("Format", self.format_combo))
        group.add(self._row("Resolution", self.resolution_combo))
        group.add(self._row("Aspect ratio", self.aspect_combo))
        group.add(self._row("Custom width", self.custom_width))
        group.add(self._row("Custom height", self.custom_height))
        group.add(self._row("Encoder", self.encoder_combo))
        group.add(self._row("Preset", self.preset_combo))
        group.add(self._row("Framerate", self.framerate_combo))
        group.add(self._row("Quality", self.quality_combo))
        group.add(self._row("Custom CRF", self.custom_crf))
        group.add(self._row("Target bitrate", self.target_bitrate_switch))
        group.add(self._row("Bitrate kbps", self.target_bitrate))
        group.add(self._row("Audio mode", self.audio_mode_combo))
        group.add(self._row("Audio codec", self.audio_codec_combo))
        group.add(self._row("Audio bitrate kbps", self.audio_bitrate))
        group.add(self._row("Loop timeline audio", self.loop_audio))

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_propagate_natural_height(True)
        scroll.set_min_content_height(360)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(group)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        cancel_button = Gtk.Button(label="Cancel")
        cancel_button.connect("clicked", lambda _button: self.close())
        export_button = Gtk.Button(label="Export")
        export_button.add_css_class("suggested-action")
        export_button.connect("clicked", self._export)
        actions.append(cancel_button)
        actions.append(export_button)

        root.append(title)
        root.append(self.output_label)
        root.append(scroll)
        root.append(actions)
        self.set_child(root)
        self._sync_audio_controls()

    def _combo(self, values: list[str], active: str) -> Gtk.ComboBoxText:
        combo = Gtk.ComboBoxText()
        for value in values:
            combo.append_text(value)
        combo.set_active(values.index(active))
        return combo

    def _row(self, title: str, suffix: Gtk.Widget) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        suffix.set_valign(Gtk.Align.CENTER)
        row.add_suffix(suffix)
        row.set_activatable_widget(suffix)
        return row

    def _choose_output(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileChooserNative(
            title="Save Export",
            transient_for=self,
            action=Gtk.FileChooserAction.SAVE,
            accept_label="Save",
            cancel_label="Cancel",
        )
        if self._output_path.parent.exists():
            from gi.repository import Gio

            dialog.set_current_folder(Gio.File.new_for_path(str(self._output_path.parent)))
        dialog.set_current_name(self._output_path.name)
        dialog.connect("response", self._output_response)
        dialog.show()

    def _output_response(self, dialog: Gtk.FileChooserNative, response: int) -> None:
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            path = Path(file.get_path()) if file and file.get_path() else None
            if path is not None:
                format_label = self.format_combo.get_active_text() or "MP4"
                _format_name, extension = self.FORMATS[format_label]
                if not path.suffix:
                    path = path.with_suffix(f".{extension}")
                self._output_path = path
                self.output_label.set_text(str(path))
        dialog.destroy()

    def _format_changed(self, _combo: Gtk.ComboBoxText) -> None:
        format_label = self.format_combo.get_active_text() or "MP4"
        format_name, extension = self.FORMATS[format_label]
        self._output_path = self._output_path.with_suffix(f".{extension}")
        self.output_label.set_text(str(self._output_path))
        is_webm = format_name == "webm"
        self.encoder_combo.set_sensitive(not is_webm)
        self.preset_combo.set_sensitive(not is_webm)
        if is_webm and (self.audio_codec_combo.get_active_text() or "Auto") in {"AAC", "MP3"}:
            self.audio_codec_combo.set_active(list(self.AUDIO_CODECS).index("Opus"))
        self._sync_audio_controls()

    def _sizing_changed(self, _combo: Gtk.ComboBoxText) -> None:
        resolution_label = self.resolution_combo.get_active_text() or "Original"
        aspect_label = self.aspect_combo.get_active_text() or "Original"
        is_custom = resolution_label == "Custom" or aspect_label == "Custom"
        self.custom_width.set_sensitive(is_custom)
        self.custom_height.set_sensitive(is_custom)

    def _quality_changed(self, _combo: Gtk.ComboBoxText) -> None:
        self.custom_crf.set_sensitive(self.quality_combo.get_active_text() == "Custom CRF")

    def _target_bitrate_changed(self, _switch: Gtk.Switch, _pspec: object) -> None:
        self.target_bitrate.set_sensitive(self.target_bitrate_switch.get_active())

    def _audio_mode_changed(self, _combo: Gtk.ComboBoxText) -> None:
        self._sync_audio_controls()

    def _audio_codec_changed(self, _combo: Gtk.ComboBoxText) -> None:
        format_label = self.format_combo.get_active_text() or "MP4"
        format_name, _extension = self.FORMATS[format_label]
        if format_name == "webm" and (self.audio_codec_combo.get_active_text() or "Auto") in {"AAC", "MP3"}:
            self.audio_codec_combo.set_active(list(self.AUDIO_CODECS).index("Opus"))
        self._sync_audio_controls()

    def _sync_audio_controls(self) -> None:
        mode_label = self.audio_mode_combo.get_active_text() or "Original audio only"
        audio_mode = self.AUDIO_MODES[mode_label]
        muted = audio_mode == "mute"
        self.audio_codec_combo.set_sensitive(not muted)
        codec_label = self.audio_codec_combo.get_active_text() or "Auto"
        self.audio_bitrate.set_sensitive(not muted and not (audio_mode == "keep" and codec_label == "Auto"))
        self.loop_audio.set_sensitive(audio_mode in {"mix", "replace"})

    def _export(self, _button: Gtk.Button) -> None:
        format_label = self.format_combo.get_active_text() or "MP4"
        format_name, extension = self.FORMATS[format_label]
        resolution_label = self.resolution_combo.get_active_text() or "Original"
        aspect_label = self.aspect_combo.get_active_text() or "Original"
        aspect_mode = self.ASPECTS[aspect_label]
        output_width, output_height = resolve_output_size(
            resolution_label,
            aspect_mode,
            int(self.custom_width.get_value()),
            int(self.custom_height.get_value()),
        )
        quality_label = self.quality_combo.get_active_text() or "Balanced"
        crf = int(self.custom_crf.get_value()) if quality_label == "Custom CRF" else self.QUALITY[quality_label]
        encoder_label = self.encoder_combo.get_active_text() or "CPU H.264"
        framerate_label = self.framerate_combo.get_active_text() or "Source"
        audio_mode_label = self.audio_mode_combo.get_active_text() or "Original audio only"
        audio_mode = self.AUDIO_MODES[audio_mode_label]
        audio_codec_label = self.audio_codec_combo.get_active_text() or "Auto"
        audio_codec = self.AUDIO_CODECS[audio_codec_label]
        audio_bitrate_kbps = (
            None
            if audio_mode == "keep" and audio_codec is None
            else int(self.audio_bitrate.get_value())
        )
        output_path = self._output_path
        if output_path.suffix.lower() != f".{extension}":
            output_path = output_path.with_suffix(f".{extension}")
        self._on_export(
            DialogExportOptions(
                output_path=output_path,
                format_name=format_name,
                extension=extension,
                output_width=output_width,
                output_height=output_height,
                aspect_mode=aspect_mode,
                video_crf=crf,
                video_encoder=self.encoder_options.get(encoder_label, "libx264"),
                video_preset=self.preset_combo.get_active_text() or "medium",
                target_video_bitrate_kbps=(
                    int(self.target_bitrate.get_value()) if self.target_bitrate_switch.get_active() else None
                ),
                framerate=self.FRAMERATES[framerate_label],
                audio_codec=audio_codec,
                audio_bitrate_kbps=audio_bitrate_kbps,
                audio_mode=audio_mode,
                loop_timeline_audio=self.loop_audio.get_active(),
            )
        )
        self.close()
