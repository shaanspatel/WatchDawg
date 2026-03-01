from __future__ import annotations

import json
import math
import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Iterable, Optional

from sentinel_dog.config import SentinelConfig
from sentinel_dog.models import PersonObservation
from sentinel_dog.orchestrator import SentinelOrchestrator


def parse_topic_list(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def extract_transcript_text(msg: object) -> str | None:
    """Extract likely speech text from unitree_api Request/Response messages."""
    candidates: list[str] = []
    for attr in ("parameter", "data"):
        value = getattr(msg, attr, "")
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())

    binary = getattr(msg, "binary", None)
    if isinstance(binary, Iterable):
        try:
            data = bytes(int(x) & 0xFF for x in binary)
            decoded = data.decode("utf-8", errors="ignore").strip()
            if decoded:
                candidates.append(decoded)
        except (TypeError, ValueError):
            pass

    for raw in candidates:
        parsed = _parse_text_candidate(raw)
        if parsed:
            return parsed
    return None


def _parse_text_candidate(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None

    # JSON payloads are common on Unitree API topics.
    if (text.startswith("{") and text.endswith("}")) or (
        text.startswith("[") and text.endswith("]")
    ):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return text if _looks_human_text(text) else None
        extracted = _extract_from_obj(obj)
        if extracted:
            return extracted
        return text if _looks_human_text(text) else None

    return text if _looks_human_text(text) else None


def _extract_from_obj(obj: object) -> str | None:
    keys = ("text", "transcript", "query", "content", "message", "cmd", "data")
    if isinstance(obj, str):
        return obj.strip() or None
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for v in obj.values():
            nested = _extract_from_obj(v)
            if nested:
                return nested
    if isinstance(obj, list):
        for item in obj:
            nested = _extract_from_obj(item)
            if nested:
                return nested
    return None


def _looks_human_text(text: str) -> bool:
    if len(text) < 2 or len(text) > 500:
        return False
    alpha = sum(ch.isalpha() for ch in text)
    return alpha >= 2


@dataclass
class TranscriptItem:
    timestamp: float
    topic: str
    text: str


class RosTranscriptListener:
    """Optional ROS2 transcript listener from robot voice topics."""

    def __init__(self, topics: list[str]) -> None:
        self.topics = topics
        self.items: queue.Queue[TranscriptItem] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_text = ""
        self._last_text_ts = 0.0
        self._start_error: str | None = None
        self._ready = False

    @property
    def start_error(self) -> str | None:
        return self._start_error

    def start(self) -> bool:
        try:
            import rclpy
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
            from unitree_api.msg import Request, Response
        except Exception as exc:
            self._start_error = f"ros_transcript_unavailable:{exc.__class__.__name__}"
            return False

        self._rclpy = rclpy
        self._executor = None
        self._node = None
        self._subs = []
        try:
            # rclpy must be initialized before creating executors/nodes.
            if not self._rclpy.ok():
                self._rclpy.init(args=None)
            self._executor = SingleThreadedExecutor()
            self._node = self._rclpy.create_node("sentinel_live_transcript_listener")
            qos = QoSProfile(depth=20)
            qos.reliability = ReliabilityPolicy.BEST_EFFORT
            qos.durability = DurabilityPolicy.VOLATILE

            for topic in self.topics:
                msg_t = Response if "response" in topic else Request
                sub = self._node.create_subscription(
                    msg_t,
                    topic,
                    lambda msg, t=topic: self._on_msg(msg, t),
                    qos,
                )
                self._subs.append(sub)

            self._executor.add_node(self._node)
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
            self._ready = True
            return True
        except Exception as exc:
            self._start_error = (
                f"ros_transcript_start_failed:{exc.__class__.__name__}:{exc}"
            )
            self._safe_shutdown()
            return False

    def _spin(self) -> None:
        try:
            while not self._stop.is_set():
                self._executor.spin_once(timeout_sec=0.1)
        finally:
            self._safe_shutdown()

    def _safe_shutdown(self) -> None:
        try:
            if self._executor is not None and self._node is not None:
                self._executor.remove_node(self._node)
        except Exception:
            pass
        try:
            if self._node is not None:
                self._node.destroy_node()
        except Exception:
            pass
        try:
            if hasattr(self, "_rclpy") and self._rclpy.ok():
                self._rclpy.shutdown()
        except Exception:
            pass

    def _on_msg(self, msg: object, topic: str) -> None:
        text = extract_transcript_text(msg)
        if not text:
            return
        now = time.time()
        # Deduplicate repeated transcript spam.
        if text == self._last_text and (now - self._last_text_ts) < 1.2:
            return
        self._last_text = text
        self._last_text_ts = now
        self.items.put(TranscriptItem(timestamp=now, topic=topic, text=text))

    def drain(self) -> list[TranscriptItem]:
        out: list[TranscriptItem] = []
        while True:
            try:
                out.append(self.items.get_nowait())
            except queue.Empty:
                break
        return out

    def close(self) -> None:
        if not self._ready:
            return
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)


class CameraObservationSource:
    """Best-effort camera source that emits PersonObservation from person bboxes."""

    def __init__(
        self,
        camera_index: int,
        camera_pipeline: str,
        auto_scan: bool,
        scan_max_index: int,
        width: int,
        height: int,
        detection_fps: float,
        show_preview: bool,
    ) -> None:
        self.camera_index = camera_index
        self.camera_pipeline = (camera_pipeline or "").strip()
        self.auto_scan = bool(auto_scan)
        self.scan_max_index = max(1, int(scan_max_index))
        self.width = width
        self.height = height
        self.detection_fps = max(1.0, detection_fps)
        self.show_preview = show_preview
        self._last_emit_ts = 0.0
        self._prev_cx = 0.0
        self._prev_cy = 0.0
        self._prev_ts = 0.0
        self._last_bbox: tuple[int, int, int, int] | None = None
        self._last_bbox_ts = 0.0

        import cv2

        self.cv2 = cv2
        self.cap, source_name, attempted = self._open_capture()
        if not self.cap.isOpened():
            joined = ", ".join(attempted)
            raise RuntimeError(f"camera_open_failed source={source_name} attempted=[{joined}]")
        print(f"[LIVE] camera source: {source_name}")

        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        self.bg_sub = cv2.createBackgroundSubtractorMOG2(
            history=300, varThreshold=25, detectShadows=False
        )

    def _open_capture(self) -> tuple[object, str, list[str]]:
        attempted: list[str] = []
        candidates: list[tuple[str, object]] = []

        if self.camera_pipeline:
            candidates.append(
                (
                    "gstreamer_pipeline",
                    lambda: self.cv2.VideoCapture(self.camera_pipeline, self.cv2.CAP_GSTREAMER),
                )
            )

        candidates.append((f"index:{self.camera_index}", lambda i=self.camera_index: self._open_index_capture(i)))

        if self.auto_scan:
            for idx in range(self.scan_max_index):
                if idx == self.camera_index:
                    continue
                candidates.append((f"index:{idx}", lambda i=idx: self._open_index_capture(i)))

            # Also try explicit /dev/video* paths that may not map cleanly to low indices.
            for idx in range(self.scan_max_index, self.scan_max_index + 8):
                dev_path = f"/dev/video{idx}"
                if not os.path.exists(dev_path):
                    continue
                candidates.append((dev_path, lambda p=dev_path: self._open_path_capture(p)))

        for label, opener in candidates:
            attempted.append(label)
            cap = opener()
            if not cap or not cap.isOpened():
                try:
                    cap.release()
                except Exception:
                    pass
                continue
            cap.set(self.cv2.CAP_PROP_FRAME_WIDTH, float(self.width))
            cap.set(self.cv2.CAP_PROP_FRAME_HEIGHT, float(self.height))
            if self._probe_cap(cap, timeout_sec=1.8):
                return cap, label, attempted
            attempted[-1] = f"{label}(unreadable)"
            cap.release()

        # Return a closed capture object so caller can emit a clear error.
        return self.cv2.VideoCapture(self.camera_index), f"index:{self.camera_index}", attempted

    def _open_index_capture(self, index: int):
        # Prefer V4L2 backend for index scans to avoid noisy GStreamer probe logs.
        if hasattr(self.cv2, "CAP_V4L2"):
            cap = self.cv2.VideoCapture(index, self.cv2.CAP_V4L2)
            if cap.isOpened():
                return cap
            cap.release()
        return self.cv2.VideoCapture(index)

    def _open_path_capture(self, path: str):
        if hasattr(self.cv2, "CAP_V4L2"):
            cap = self.cv2.VideoCapture(path, self.cv2.CAP_V4L2)
            if cap.isOpened():
                return cap
            cap.release()
        return self.cv2.VideoCapture(path)

    def _probe_cap(self, cap, timeout_sec: float = 2.0) -> bool:
        end = time.time() + max(0.2, timeout_sec)
        while time.time() < end:
            ok, frame = cap.read()
            if ok and frame is not None:
                return True
            time.sleep(0.05)
        return False

    def next_observation(self) -> PersonObservation | None:
        target_period = 1.0 / self.detection_fps
        now = time.time()
        if now - self._last_emit_ts < target_period:
            return None

        ok, frame = self.cap.read()
        if not ok or frame is None:
            return None
        ts = time.time()

        bbox = self._detect_bbox(frame)
        if bbox is not None:
            self._last_bbox = bbox
            self._last_bbox_ts = ts
        elif self._last_bbox and (ts - self._last_bbox_ts) < 8.0:
            # Hold latest bbox briefly to support dwell-based confirmation.
            bbox = self._last_bbox

        if bbox is None:
            if self.show_preview:
                self.cv2.imshow("Sentinel Live", frame)
                self.cv2.waitKey(1)
            return None

        x, y, w, h = bbox
        cx = x + (w / 2.0)
        cy = y + (h / 2.0)
        motion = 0.0
        if self._prev_ts > 0:
            dt = max(1e-3, ts - self._prev_ts)
            dist = math.hypot(cx - self._prev_cx, cy - self._prev_cy)
            frame_h = float(frame.shape[0]) if frame is not None else float(self.height)
            motion = min(1.0, (dist / dt) / max(1.0, frame_h))

        self._prev_cx, self._prev_cy, self._prev_ts = cx, cy, ts
        self._last_emit_ts = ts

        if self.show_preview:
            self.cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
            self.cv2.putText(
                frame,
                f"h={h:.0f} w={w:.0f} motion={motion:.2f}",
                (10, 28),
                self.cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 255, 255),
                2,
            )
            self.cv2.imshow("Sentinel Live", frame)
            self.cv2.waitKey(1)

        return PersonObservation(
            timestamp=ts,
            height=float(h),
            width=float(w),
            centroid_y=float(cy),
            motion=float(motion),
        )

    def _detect_bbox(self, frame) -> tuple[int, int, int, int] | None:
        # 1) HOG people detector works best on color RGB-like streams.
        rects, _weights = self.hog.detectMultiScale(
            frame, winStride=(8, 8), padding=(8, 8), scale=1.05
        )
        if len(rects) > 0:
            frame_h, frame_w = frame.shape[:2]
            frame_area = float(frame_w * frame_h)
            valid = []
            for r in rects:
                x, y, w, h = int(r[0]), int(r[1]), int(r[2]), int(r[3])
                area = float(max(1, w * h))
                if area > frame_area * 0.75:
                    continue
                if w >= int(frame_w * 0.95) or h >= int(frame_h * 0.95):
                    continue
                valid.append((x, y, w, h))
            if valid:
                bx, by, bw, bh = max(valid, key=lambda r: int(r[2]) * int(r[3]))
                return int(bx), int(by), int(bw), int(bh)

        # 2) Fallback for depth/mono streams: moving foreground contour bbox.
        # This is less semantically precise than HOG but works better on RealSense feeds.
        gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
        blur = self.cv2.GaussianBlur(gray, (5, 5), 0)
        fg = self.bg_sub.apply(blur)
        _, fg = self.cv2.threshold(fg, 200, 255, self.cv2.THRESH_BINARY)
        kernel = self.cv2.getStructuringElement(self.cv2.MORPH_ELLIPSE, (5, 5))
        fg = self.cv2.morphologyEx(fg, self.cv2.MORPH_OPEN, kernel, iterations=1)
        fg = self.cv2.morphologyEx(fg, self.cv2.MORPH_CLOSE, kernel, iterations=2)

        contours, _ = self.cv2.findContours(
            fg, self.cv2.RETR_EXTERNAL, self.cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            return None

        frame_h, frame_w = gray.shape[:2]
        min_area = max(1200, int(0.01 * frame_w * frame_h))
        best_bbox: tuple[int, int, int, int] | None = None
        best_score = 0.0
        for c in contours:
            area = float(self.cv2.contourArea(c))
            if area < min_area:
                continue
            x, y, w, h = self.cv2.boundingRect(c)
            if w < 20 or h < 20:
                continue
            box_area = float(max(1, w * h))
            if box_area > frame_w * frame_h * 0.75:
                continue
            if w >= int(frame_w * 0.95) or h >= int(frame_h * 0.95):
                continue
            fill = area / max(1.0, float(w * h))
            # Favor large, compact blobs.
            score = area * (0.5 + min(1.0, fill))
            if score > best_score:
                best_score = score
                best_bbox = (int(x), int(y), int(w), int(h))
        return best_bbox

    def close(self) -> None:
        self.cap.release()
        if self.show_preview:
            self.cv2.destroyAllWindows()


def run_live_session(
    orchestrator: SentinelOrchestrator,
    config: SentinelConfig,
    *,
    camera_index: int | None = None,
    camera_pipeline: str | None = None,
    show_preview: bool | None = None,
    enable_mic: bool | None = None,
    max_runtime_sec: float | None = None,
) -> None:
    cam_idx = config.live_camera_index if camera_index is None else camera_index
    cam_pipeline = config.live_camera_pipeline if camera_pipeline is None else camera_pipeline
    preview = config.live_show_preview if show_preview is None else show_preview
    mic = config.live_enable_mic if enable_mic is None else enable_mic
    max_sec = config.live_max_runtime_sec if max_runtime_sec is None else max_runtime_sec

    source = CameraObservationSource(
        camera_index=cam_idx,
        camera_pipeline=cam_pipeline,
        auto_scan=config.live_camera_auto_scan,
        scan_max_index=config.live_camera_scan_max_index,
        width=config.live_camera_width,
        height=config.live_camera_height,
        detection_fps=config.live_detection_fps,
        show_preview=preview,
    )

    listener: RosTranscriptListener | None = None
    if mic:
        topics = parse_topic_list(config.live_transcript_topics)
        listener = RosTranscriptListener(topics)
        if listener.start():
            print(f"[LIVE] mic topics active: {topics}")
        else:
            print(f"[LIVE] mic disabled: {listener.start_error}")

    start = time.time()
    last_status_ts = 0.0
    print("[LIVE] started. Press Ctrl+C to stop.")
    try:
        while True:
            now = time.time()
            if max_sec and max_sec > 0 and (now - start) >= max_sec:
                print(f"[LIVE] max runtime reached ({max_sec:.1f}s)")
                break

            obs = source.next_observation()
            if obs:
                events = orchestrator.process_observation(obs)
                for event in events:
                    if event.type in {"fall_possible", "fall_confirmed", "recovery_detected"}:
                        print(f"[LIVE][VISION] {event.type} {event.payload}")
                    elif event.type in {"robot_status", "checkin_timeout", "alert_sent"}:
                        print(f"[LIVE][FLOW] {event.type} {event.payload}")

            if listener:
                for item in listener.drain():
                    print(f"[LIVE][MIC] {item.topic}: {item.text}")
                    events = orchestrator.process_transcript(item.text, now_ts=item.timestamp)
                    for event in events:
                        if event.type in {"voice_distress", "alert_sent", "robot_status"}:
                            print(f"[LIVE][FLOW] {event.type} {event.payload}")

            if now - last_status_ts > 3.0:
                snap = orchestrator.debug_snapshot()
                print(
                    "[LIVE][STATE] "
                    f"{snap['state']} events={snap['events']} sent_messages={snap['sent_messages']}"
                )
                last_status_ts = now

            time.sleep(0.02)
    except KeyboardInterrupt:
        print("\n[LIVE] interrupted by user")
    finally:
        source.close()
        if listener:
            listener.close()
