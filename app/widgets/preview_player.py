from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from cairo import Context as CairoContext
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst, Gtk

Gst.init(None)


class PreviewPlayer(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)

        self._source_duration = 0.0
        self._duration = 0.0
        self._timeline_position = 0.0
        self._source_width = 0
        self._source_height = 0
        self._is_playing = False
        self._in_gap = False
        self._gap_last_monotonic = 0.0
        self._pending_seek_target: float | None = None
        self._crop_enabled = False
        self._crop = [0.0, 0.0, 1.0, 1.0]
        self._applied_crop_enabled = False
        self._applied_crop = self._crop.copy()
        self._aspect_ratio: float | None = None
        self._drag_mode: str | None = None
        self._drag_origin: tuple[float, float] = (0.0, 0.0)
        self._drag_crop = self._crop.copy()
        self._video_segments: list[object] = []
        self._original_audio_clips: list[object] = []
        self._original_audio_enabled = True
        self._timeline_audio_clips: list[object] = []
        self._audio_players: dict[str, Gst.Element] = {}
        self.on_position_changed: Callable[[float, bool], None] | None = None
        self.on_crop_changed: Callable[[bool, float, float, float, float], None] | None = None
        self.on_crop_mode_changed: Callable[[bool], None] | None = None

        overlay = Gtk.Overlay()
        overlay.set_hexpand(True)
        overlay.set_vexpand(True)
        overlay.set_size_request(640, 360)

        self.video = Gtk.Video(hexpand=True, vexpand=True)
        self.video.set_size_request(640, 360)
        self.video.set_autoplay(False)
        overlay.set_child(self.video)

        self.crop_area = Gtk.DrawingArea()
        self.crop_area.set_hexpand(True)
        self.crop_area.set_vexpand(True)
        self.crop_area.set_draw_func(self._draw_crop_overlay)
        overlay.add_overlay(self.crop_area)
        self.crop_area.set_can_target(False)

        preview_click = Gtk.GestureClick()
        preview_click.connect("released", self._preview_clicked)
        overlay.add_controller(preview_click)

        click = Gtk.GestureClick()
        click.connect("pressed", self._crop_click_pressed)
        self.crop_area.add_controller(click)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._crop_drag_begin)
        drag.connect("drag-update", self._crop_drag_update)
        drag.connect("drag-end", self._crop_drag_end)
        self.crop_area.add_controller(drag)

        self.crop_tools_revealer = Gtk.Revealer()
        self.crop_tools_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        crop_tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        crop_tools.set_halign(Gtk.Align.CENTER)
        self.apply_crop_button = Gtk.Button(label="Apply")
        self.apply_crop_button.connect("clicked", self._apply_crop)
        self.apply_crop_button.set_visible(False)
        self.cancel_crop_button = Gtk.Button(label="Decline")
        self.cancel_crop_button.connect("clicked", self._cancel_crop)
        self.cancel_crop_button.set_visible(False)
        self.aspect_combo = Gtk.ComboBoxText()
        for item in ("Free", "1:1", "16:9", "9:16", "4:3"):
            self.aspect_combo.append_text(item)
        self.aspect_combo.set_active(0)
        self.aspect_combo.connect("changed", self._aspect_changed)
        fit_button = Gtk.Button(label="Fit")
        fit_button.connect("clicked", self._fit_crop)
        center_button = Gtk.Button(label="Center")
        center_button.connect("clicked", self._center_crop)
        reset_button = Gtk.Button(label="Reset")
        reset_button.connect("clicked", self._reset_crop)
        for child in (
            self.apply_crop_button,
            self.cancel_crop_button,
            self.aspect_combo,
            fit_button,
            center_button,
            reset_button,
        ):
            crop_tools.append(child)
        self.crop_tools_revealer.set_child(crop_tools)

        self._aspect_frame = Gtk.AspectFrame()
        self._aspect_frame.set_hexpand(True)
        self._aspect_frame.set_vexpand(True)
        self._aspect_frame.set_xalign(0.5)
        self._aspect_frame.set_yalign(0.5)
        self._aspect_frame.set_ratio(16 / 9)
        self._aspect_frame.set_obey_child(False)
        self._aspect_frame.set_child(overlay)
        self.append(self._aspect_frame)
        self._hide_builtin_video_controls()

        self._timer_id: int | None = GLib.timeout_add(80, self._refresh_position)

    def cleanup(self) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        stream = self.video.get_media_stream()
        if stream is not None:
            stream.pause()
        self._is_playing = False
        self._stop_timeline_audio()

    def load_file(self, path: str, duration: float) -> None:
        self._source_duration = max(duration, 0.0)
        self._duration = self._source_duration
        self._timeline_position = 0.0
        self._is_playing = False
        self._in_gap = False
        self._pending_seek_target = None
        self._stop_timeline_audio()
        self.video.set_file(Gio.File.new_for_path(path))
        GLib.idle_add(self._hide_builtin_video_controls)
        self._emit_position(0.0)

    def set_timeline_segments(
        self,
        video_segments: list[object],
        original_audio_clips: list[object],
        timeline_duration: float,
    ) -> None:
        self._video_segments = sorted(
            (seg for seg in video_segments if float(getattr(seg, "duration", 0.0)) > 0),
            key=lambda seg: float(getattr(seg, "timeline_start", 0.0)),
        )
        self._original_audio_clips = list(original_audio_clips)
        self._duration = max(float(timeline_duration), 0.0)
        self._timeline_position = min(max(self._timeline_position, 0.0), self._duration)
        self._apply_stream_mute(self._timeline_position)
        if not self._is_playing:
            seg = self._segment_at(self._timeline_position)
            stream = self.video.get_media_stream()
            if seg is not None and stream is not None:
                source_target = float(getattr(seg, "source_in", 0.0)) + (
                    self._timeline_position - float(getattr(seg, "timeline_start", 0.0))
                )
                raw = self._raw_stream_position()
                if abs(raw - source_target) > 0.08:
                    self._seek_stream(stream, source_target)

    def set_source_size(self, width: int, height: int) -> None:
        self._source_width = max(width, 0)
        self._source_height = max(height, 0)
        if self._source_width and self._source_height:
            self._aspect_frame.set_ratio(self._source_width / self._source_height)
        self.crop_area.queue_draw()

    def play(self) -> None:
        stream = self.video.get_media_stream()
        if stream is None or self._duration <= 0:
            return
        position = self._timeline_position
        if position >= self._duration - 0.05:
            position = 0.0
            self._timeline_position = 0.0
        self._is_playing = True
        self._position_video_for_timeline(stream, position, start_playing=True)
        self._apply_stream_mute(position)
        self._sync_timeline_audio(position)
        self._emit_position(position)

    def pause(self) -> None:
        stream = self.video.get_media_stream()
        if stream is not None:
            stream.pause()
        self._is_playing = False
        self._in_gap = False
        self._pause_timeline_audio()
        self._emit_position(self._timeline_position)

    def toggle_playback(self) -> None:
        if self._is_playing:
            self.pause()
        else:
            self.play()

    def seek(self, seconds: float) -> None:
        seconds = min(max(seconds, 0.0), self._duration)
        self._timeline_position = seconds
        stream = self.video.get_media_stream()
        if stream is not None:
            self._position_video_for_timeline(stream, seconds, start_playing=self._is_playing)
            self._apply_stream_mute(seconds)
        self._sync_timeline_audio(seconds)
        self._emit_position(seconds)

    def get_position(self) -> float:
        return self._timeline_position

    def get_duration(self) -> float:
        return self._duration

    def is_playing(self) -> bool:
        return self._is_playing

    def _raw_stream_position(self) -> float:
        stream = self.video.get_media_stream()
        if stream is None:
            return 0.0
        timestamp = stream.get_timestamp()
        return max(timestamp / 1_000_000, 0.0) if timestamp >= 0 else 0.0

    def _position_video_for_timeline(
        self,
        stream: Gtk.MediaStream,
        timeline_pos: float,
        start_playing: bool,
    ) -> None:
        if not self._video_segments:
            self._in_gap = False
            self._seek_stream(stream, timeline_pos)
            if start_playing:
                stream.play()
            return
        seg = self._segment_at(timeline_pos)
        if seg is not None:
            self._in_gap = False
            source_sec = float(getattr(seg, "source_in", 0.0)) + (
                timeline_pos - float(getattr(seg, "timeline_start", 0.0))
            )
            self._seek_stream(stream, source_sec)
            if start_playing:
                stream.play()
            else:
                stream.pause()
        else:
            self._in_gap = True
            self._gap_last_monotonic = GLib.get_monotonic_time() / 1_000_000
            stream.pause()
            next_seg = self._next_segment_after(timeline_pos)
            if next_seg is not None:
                self._seek_stream(stream, float(getattr(next_seg, "source_in", 0.0)))

    def _refresh_position(self) -> bool:
        if self._duration <= 0:
            return True
        self._apply_stream_mute(self._timeline_position)
        if not self._is_playing:
            return True

        stream = self.video.get_media_stream()
        if stream is None:
            return True

        if not self._video_segments:
            current = self._raw_stream_position()
            self._timeline_position = min(current, self._duration)
            if current >= self._duration - 0.05:
                self._finish_playback(self._duration)
            else:
                self._sync_timeline_audio(self._timeline_position)
                self._emit_position(self._timeline_position)
            return True

        if self._in_gap:
            now = GLib.get_monotonic_time() / 1_000_000
            elapsed = max(now - self._gap_last_monotonic, 0.0)
            self._gap_last_monotonic = now
            self._timeline_position = min(self._timeline_position + elapsed, self._duration)
            if self._timeline_position >= self._duration - 0.03:
                self._finish_playback(self._duration)
                return True
            seg = self._segment_at(self._timeline_position)
            if seg is not None:
                self._in_gap = False
                source_sec = float(getattr(seg, "source_in", 0.0)) + (
                    self._timeline_position - float(getattr(seg, "timeline_start", 0.0))
                )
                self._seek_stream(stream, source_sec)
                stream.play()
                self._apply_stream_mute(self._timeline_position)
            self._sync_timeline_audio(self._timeline_position)
            self._emit_position(self._timeline_position)
            return True

        seg = self._segment_at(self._timeline_position)
        if seg is None:
            self._in_gap = True
            self._gap_last_monotonic = GLib.get_monotonic_time() / 1_000_000
            stream.pause()
            return True

        seg_in = float(getattr(seg, "source_in", 0.0))
        seg_out = float(getattr(seg, "source_out", 0.0))
        seg_t_start = float(getattr(seg, "timeline_start", 0.0))
        seg_t_end = float(getattr(seg, "timeline_end", 0.0))
        raw = self._raw_stream_position()

        if self._pending_seek_target is not None:
            if abs(raw - self._pending_seek_target) <= 0.25:
                self._pending_seek_target = None
            else:
                return True

        if raw >= seg_out - 0.04 or stream.get_ended():
            next_seg = self._next_segment_after(seg_t_end - 0.02)
            if next_seg is not None:
                next_t_start = float(getattr(next_seg, "timeline_start", 0.0))
                next_in = float(getattr(next_seg, "source_in", 0.0))
                if next_t_start <= seg_t_end + 0.04:
                    self._timeline_position = next_t_start
                    self._seek_stream(stream, next_in)
                    stream.play()
                else:
                    self._in_gap = True
                    self._timeline_position = seg_t_end
                    self._gap_last_monotonic = GLib.get_monotonic_time() / 1_000_000
                    stream.pause()
                self._apply_stream_mute(self._timeline_position)
                self._sync_timeline_audio(self._timeline_position)
                self._emit_position(self._timeline_position)
                return True
            if self._duration > seg_t_end + 0.05:
                self._in_gap = True
                self._timeline_position = seg_t_end
                self._gap_last_monotonic = GLib.get_monotonic_time() / 1_000_000
                stream.pause()
                self._apply_stream_mute(self._timeline_position)
                self._sync_timeline_audio(self._timeline_position)
                self._emit_position(self._timeline_position)
                return True
            self._finish_playback(self._duration)
            return True

        if seg_in - 0.15 <= raw <= seg_out + 0.15:
            mapped = seg_t_start + (raw - seg_in)
            self._timeline_position = min(max(mapped, seg_t_start), seg_t_end)
        self._sync_timeline_audio(self._timeline_position)
        self._emit_position(self._timeline_position)
        return True

    def _segment_at(self, timeline_pos: float) -> object | None:
        for seg in self._video_segments:
            t_start = float(getattr(seg, "timeline_start", 0.0))
            t_end = float(getattr(seg, "timeline_end", 0.0))
            if t_start <= timeline_pos < t_end:
                return seg
        return None

    def _next_segment_after(self, timeline_pos: float) -> object | None:
        for seg in self._video_segments:
            t_start = float(getattr(seg, "timeline_start", 0.0))
            if t_start > timeline_pos + 1e-4:
                return seg
        return None

    def _finish_playback(self, position: float) -> None:
        stream = self.video.get_media_stream()
        if stream is not None:
            stream.pause()
        self._is_playing = False
        self._in_gap = False
        self._timeline_position = min(position, self._duration)
        self._pause_timeline_audio()
        self._emit_position(self._timeline_position)

    def _seek_stream(self, stream: Gtk.MediaStream, seconds: float) -> None:
        target = max(seconds, 0.0)
        self._pending_seek_target = target
        stream.seek(int(target * 1_000_000))

    def _hide_builtin_video_controls(self) -> bool:
        self._hide_media_controls(self.video)
        return False

    def _hide_media_controls(self, widget: Gtk.Widget) -> None:
        child = widget.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            if isinstance(child, Gtk.MediaControls):
                child.set_visible(False)
                child.set_can_target(False)
            self._hide_media_controls(child)
            child = next_child

    def _emit_position(self, position: float | None = None) -> None:
        if self.on_position_changed is not None:
            self.on_position_changed(self._timeline_position if position is None else position, self._is_playing)

    def set_crop(self, enabled: bool, x: float, y: float, width: float, height: float) -> None:
        self._crop_enabled = enabled
        self._crop = [x, y, width, height]
        self._applied_crop_enabled = enabled
        self._applied_crop = self._crop.copy()
        self.crop_area.set_can_target(enabled)
        self.crop_tools_revealer.set_reveal_child(enabled)
        self._set_crop_approval_visible(False)
        self.crop_area.queue_draw()
        self._emit_crop_mode()

    def set_crop_mode(self, enabled: bool) -> None:
        self._crop_enabled = enabled
        self.crop_area.set_can_target(enabled)
        self.crop_tools_revealer.set_reveal_child(enabled)
        if not enabled:
            self._drag_mode = None
            self._set_crop_approval_visible(False)
        else:
            self._stage_crop()
        self.crop_area.queue_draw()
        self._emit_crop_mode()

    def set_timeline_audio_clips(self, clips: list[object]) -> None:
        self._timeline_audio_clips = list(clips)
        active_ids = {str(getattr(clip, "id", "")) for clip in self._timeline_audio_clips}
        for clip_id in list(self._audio_players):
            if clip_id not in active_ids:
                player = self._audio_players.pop(clip_id)
                player.set_state(Gst.State.NULL)
        self._sync_timeline_audio(self._timeline_position)

    def set_original_audio_preview_enabled(self, enabled: bool) -> None:
        self._original_audio_enabled = enabled
        self._apply_stream_mute(self._timeline_position)

    def _apply_stream_mute(self, timeline_pos: float) -> None:
        stream = self.video.get_media_stream()
        if stream is None or not hasattr(stream, "set_muted"):
            return
        if not self._original_audio_enabled or self._in_gap:
            stream.set_muted(True)
            return
        seg = self._segment_at(timeline_pos)
        if seg is not None:
            group_id = getattr(seg, "linked_group_id", None)
            if group_id is not None:
                linked = [
                    clip
                    for clip in self._original_audio_clips
                    if getattr(clip, "linked_group_id", None) == group_id
                ]
                if not linked or any(getattr(clip, "muted", False) for clip in linked):
                    stream.set_muted(True)
                    return
        stream.set_muted(False)

    def _draw_crop_overlay(self, _area: Gtk.DrawingArea, cr: CairoContext, width: int, height: int) -> None:
        if not self._crop_enabled:
            return
        x, y, crop_w, crop_h = self._crop_rect_pixels(width, height)
        cr.set_source_rgba(0, 0, 0, 0.42)
        cr.rectangle(0, 0, width, y)
        cr.rectangle(0, y, x, crop_h)
        cr.rectangle(x + crop_w, y, width - x - crop_w, crop_h)
        cr.rectangle(0, y + crop_h, width, height - y - crop_h)
        cr.fill()

        cr.set_source_rgba(1, 1, 1, 0.96)
        cr.set_line_width(2)
        cr.rectangle(x, y, crop_w, crop_h)
        cr.stroke()

        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.set_line_width(1)
        for i in (1, 2):
            gx = x + crop_w * i / 3
            gy = y + crop_h * i / 3
            cr.move_to(gx, y)
            cr.line_to(gx, y + crop_h)
            cr.move_to(x, gy)
            cr.line_to(x + crop_w, gy)
        cr.stroke()

        cr.set_source_rgba(1, 1, 1, 0.95)
        for hx, hy in self._handle_points(x, y, crop_w, crop_h):
            cr.rectangle(hx - 4, hy - 4, 8, 8)
            cr.fill()

        cr.select_font_face("Sans")
        cr.set_font_size(12)
        if self._source_width and self._source_height:
            label = f"{int(self._crop[2] * self._source_width)} x {int(self._crop[3] * self._source_height)}"
        else:
            label = f"{int(self._crop[2] * 100)}% x {int(self._crop[3] * 100)}%"
        cr.move_to(x + 8, max(y + 18, 18))
        cr.show_text(label)

    def _crop_click_pressed(self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float) -> None:
        if not self._crop_enabled:
            return
        self._drag_mode = self._hit_crop(x, y) or "draw"
        if self._drag_mode == "draw":
            px, py = self._point_to_crop(x, y)
            self._crop = [px, py, 0.01, 0.01]
            self._stage_crop()

    def _crop_drag_begin(self, _gesture: Gtk.GestureDrag, x: float, y: float) -> None:
        if not self._crop_enabled:
            return
        self._drag_origin = (x, y)
        self._drag_crop = self._crop.copy()
        self._drag_mode = self._hit_crop(x, y) or "move"

    def _crop_drag_update(self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        if not self._crop_enabled:
            return
        _vx, _vy, video_w, video_h = self._video_rect(self.crop_area.get_width(), self.crop_area.get_height())
        dx = offset_x / max(video_w, 1)
        dy = offset_y / max(video_h, 1)
        x, y, crop_w, crop_h = self._drag_crop

        if self._drag_mode == "move":
            x = min(max(x + dx, 0.0), 1.0 - crop_w)
            y = min(max(y + dy, 0.0), 1.0 - crop_h)
        elif self._drag_mode in ("nw", "w", "sw"):
            new_x = min(max(x + dx, 0.0), x + crop_w - 0.05)
            crop_w = crop_w + (x - new_x)
            x = new_x
        elif self._drag_mode in ("ne", "e", "se"):
            crop_w = min(max(crop_w + dx, 0.05), 1.0 - x)

        if self._drag_mode in ("nw", "n", "ne"):
            new_y = min(max(y + dy, 0.0), y + crop_h - 0.05)
            crop_h = crop_h + (y - new_y)
            y = new_y
        elif self._drag_mode in ("sw", "s", "se"):
            crop_h = min(max(crop_h + dy, 0.05), 1.0 - y)

        if self._drag_mode == "draw":
            ox, oy = self._drag_origin
            start_x, start_y = self._point_to_crop(ox, oy)
            end_x, end_y = self._point_to_crop(ox + offset_x, oy + offset_y)
            x = min(start_x, end_x)
            y = min(start_y, end_y)
            crop_w = abs(end_x - start_x)
            crop_h = abs(end_y - start_y)

        self._crop = self._apply_aspect([x, y, crop_w, crop_h])
        self._stage_crop()

    def _crop_drag_end(self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float) -> None:
        self._drag_mode = None

    def _hit_crop(self, x: float, y: float) -> str | None:
        rx, ry, rw, rh = self._crop_rect_pixels(self.crop_area.get_width(), self.crop_area.get_height())
        handles = {
            "nw": (rx, ry),
            "n": (rx + rw / 2, ry),
            "ne": (rx + rw, ry),
            "e": (rx + rw, ry + rh / 2),
            "se": (rx + rw, ry + rh),
            "s": (rx + rw / 2, ry + rh),
            "sw": (rx, ry + rh),
            "w": (rx, ry + rh / 2),
        }
        for name, (hx, hy) in handles.items():
            if abs(x - hx) <= 12 and abs(y - hy) <= 12:
                return name
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return "move"
        return None

    def _handle_points(self, x: float, y: float, width: float, height: float) -> list[tuple[float, float]]:
        return [
            (x, y),
            (x + width / 2, y),
            (x + width, y),
            (x + width, y + height / 2),
            (x + width, y + height),
            (x + width / 2, y + height),
            (x, y + height),
            (x, y + height / 2),
        ]

    def _crop_rect_pixels(self, width: int, height: int) -> tuple[float, float, float, float]:
        video_x, video_y, video_w, video_h = self._video_rect(width, height)
        return (
            video_x + self._crop[0] * video_w,
            video_y + self._crop[1] * video_h,
            self._crop[2] * video_w,
            self._crop[3] * video_h,
        )

    def _video_rect(self, width: int, height: int) -> tuple[float, float, float, float]:
        if self._source_width <= 0 or self._source_height <= 0:
            return 0.0, 0.0, float(width), float(height)
        source_ratio = self._source_width / self._source_height
        area_ratio = max(width, 1) / max(height, 1)
        if area_ratio > source_ratio:
            video_h = float(height)
            video_w = video_h * source_ratio
            video_x = (width - video_w) / 2
            return video_x, 0.0, video_w, video_h
        video_w = float(width)
        video_h = video_w / source_ratio
        video_y = (height - video_h) / 2
        return 0.0, video_y, video_w, video_h

    def _point_to_crop(self, x: float, y: float) -> tuple[float, float]:
        video_x, video_y, video_w, video_h = self._video_rect(
            self.crop_area.get_width(),
            self.crop_area.get_height(),
        )
        return (
            min(max((x - video_x) / max(video_w, 1), 0.0), 1.0),
            min(max((y - video_y) / max(video_h, 1), 0.0), 1.0),
        )

    def _aspect_changed(self, combo: Gtk.ComboBoxText) -> None:
        label = combo.get_active_text() or "Free"
        self._aspect_ratio = {
            "1:1": 1.0,
            "16:9": 16 / 9,
            "9:16": 9 / 16,
            "4:3": 4 / 3,
        }.get(label)
        self._crop = self._apply_aspect(self._crop)
        self._stage_crop()

    def _fit_crop(self, _button: Gtk.Button) -> None:
        self.set_crop_mode(True)
        self._crop = self._apply_aspect([0.0, 0.0, 1.0, 1.0])
        self._stage_crop()

    def _center_crop(self, _button: Gtk.Button) -> None:
        self.set_crop_mode(True)
        self._crop[0] = (1.0 - self._crop[2]) / 2
        self._crop[1] = (1.0 - self._crop[3]) / 2
        self._stage_crop()

    def _reset_crop(self, _button: Gtk.Button) -> None:
        self._crop_enabled = False
        self.crop_area.set_can_target(False)
        self.crop_tools_revealer.set_reveal_child(False)
        self._crop = [0.0, 0.0, 1.0, 1.0]
        self._stage_crop()
        self._emit_crop_mode()

    def _apply_aspect(self, crop: list[float]) -> list[float]:
        x, y, width, height = crop
        width = min(max(width, 0.05), 1.0)
        height = min(max(height, 0.05), 1.0)
        if self._aspect_ratio is not None:
            if self._source_width and self._source_height:
                normalized_ratio = self._aspect_ratio * self._source_height / self._source_width
            else:
                area_ratio = max(self.crop_area.get_width(), 1) / max(self.crop_area.get_height(), 1)
                normalized_ratio = self._aspect_ratio / area_ratio
            if width / height > normalized_ratio:
                width = height * normalized_ratio
            else:
                height = width / normalized_ratio
        width = min(width, 1.0)
        height = min(height, 1.0)
        x = min(max(x, 0.0), 1.0 - width)
        y = min(max(y, 0.0), 1.0 - height)
        return [x, y, width, height]

    def _stage_crop(self) -> None:
        self.crop_area.queue_draw()
        self._set_crop_approval_visible(self._crop_is_pending())

    def _apply_crop(self, _button: Gtk.Button) -> None:
        enabled = self._crop_enabled
        crop = self._crop.copy()
        self._applied_crop_enabled = self._crop_enabled
        self._applied_crop = self._crop.copy()
        self._set_crop_approval_visible(False)
        if self.on_crop_changed is not None:
            self.on_crop_changed(enabled, *crop)
        self._crop_enabled = False
        self._crop = [0.0, 0.0, 1.0, 1.0]
        self._applied_crop_enabled = False
        self._applied_crop = self._crop.copy()
        self.crop_area.set_can_target(False)
        self.crop_tools_revealer.set_reveal_child(False)
        self._emit_crop_mode()
        self.crop_area.queue_draw()

    def _cancel_crop(self, _button: Gtk.Button) -> None:
        self._crop_enabled = False
        self._crop = [0.0, 0.0, 1.0, 1.0]
        self._applied_crop_enabled = False
        self._applied_crop = self._crop.copy()
        self.crop_area.set_can_target(False)
        self.crop_tools_revealer.set_reveal_child(False)
        self._set_crop_approval_visible(False)
        self._emit_crop_mode()
        self.crop_area.queue_draw()

    def _crop_is_pending(self) -> bool:
        return self._crop_enabled != self._applied_crop_enabled or self._crop != self._applied_crop

    def _set_crop_approval_visible(self, visible: bool) -> None:
        self.apply_crop_button.set_visible(visible)
        self.cancel_crop_button.set_visible(visible)

    def _emit_crop_mode(self) -> None:
        if self.on_crop_mode_changed is not None:
            self.on_crop_mode_changed(self._crop_enabled)

    def _preview_clicked(self, _gesture: Gtk.GestureClick, _n_press: int, _x: float, _y: float) -> None:
        if not self._crop_enabled:
            self.toggle_playback()

    def _sync_timeline_audio(self, position: float) -> None:
        active_targets = self._active_audio_targets(position)
        active_ids = set(active_targets)
        for clip_id, player in list(self._audio_players.items()):
            if clip_id not in active_ids:
                player.set_state(Gst.State.PAUSED)

        for clip_id, (clip, source_position) in active_targets.items():
            player = self._audio_players.get(clip_id)
            if player is None:
                player = Gst.ElementFactory.make("playbin")
                if player is None:
                    continue
                player.set_property("uri", Path(getattr(clip, "source_path")).resolve().as_uri())
                self._audio_players[clip_id] = player
            should_seek = True
            if player.current_state in {Gst.State.PLAYING, Gst.State.PAUSED}:
                success, current = player.query_position(Gst.Format.TIME)
                if success:
                    current_seconds = current / Gst.SECOND
                    should_seek = abs(current_seconds - source_position) > 0.35
            if should_seek:
                player.seek_simple(
                    Gst.Format.TIME,
                    Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                    int(source_position * Gst.SECOND),
                )
            player.set_state(Gst.State.PLAYING if self._is_playing else Gst.State.PAUSED)

    def _active_audio_targets(self, position: float) -> dict[str, tuple[object, float]]:
        targets: dict[str, tuple[object, float]] = {}
        for clip in self._timeline_audio_clips:
            if getattr(clip, "muted", False):
                continue
            clip_id = str(getattr(clip, "id", ""))
            if not clip_id:
                continue
            t_start = float(getattr(clip, "timeline_start", 0.0))
            t_end = float(getattr(clip, "timeline_end", 0.0))
            duration = max(t_end - t_start, 0.0)
            if duration <= 0 or position < t_start:
                continue
            loop = bool(getattr(clip, "loop", False))
            if not loop and position >= t_end:
                continue
            if loop and self._duration > 0 and position >= self._duration:
                continue
            clip_offset = (position - t_start) % duration if loop else (position - t_start)
            source_in = float(getattr(clip, "source_in", 0.0))
            targets[clip_id] = (clip, source_in + clip_offset)
        return targets

    def _pause_timeline_audio(self) -> None:
        for player in self._audio_players.values():
            player.set_state(Gst.State.PAUSED)

    def _stop_timeline_audio(self) -> None:
        for player in self._audio_players.values():
            player.set_state(Gst.State.NULL)
        self._audio_players.clear()
