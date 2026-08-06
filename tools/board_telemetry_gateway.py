#!/usr/bin/env python3
"""Forward physical bridge_v1 NavState frames from a UART to GCS REST.

The flight board emits fixed 96-byte NavState v3 frames over the transparent
RFD900x link. This process runs on the ground computer, re-synchronises the
byte stream on the JHDB magic, and posts only validated NavState frames to the
hardware-only GCS endpoint. Receipt time never replaces sample_time_us.
"""
# @req SR-BRIDGE-TELEM-006

from __future__ import annotations

import argparse
import os
from pathlib import Path
import select
import sys
import termios
import time
from typing import Sequence
from urllib import error, request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared.protocol.python import bridge_v1  # noqa: E402


_BAUDS = {
    57600: termios.B57600,
    115200: termios.B115200,
    230400: termios.B230400,
}


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0.0:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return value


def _nonnegative_int(raw: str) -> int:
    value = int(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("value must be non-negative")
    return value


def _open_serial(port: str, baud: int) -> int:
    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0
        attrs[4] = _BAUDS[baud]
        attrs[5] = _BAUDS[baud]
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 1
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIFLUSH)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _post_frames(url: str, token: str, frames: Sequence[bytes], timeout_s: float) -> int:
    if not frames:
        raise ValueError("cannot post an empty NavState batch")
    headers = {
        "Content-Type": "application/octet-stream",
        "Authorization": f"Bearer {token}",
    }
    req = request.Request(url, data=b"".join(frames), headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=timeout_s) as response:
            return int(response.status)
    except error.HTTPError as exc:
        try:
            exc.read(1024)
            return int(exc.code)
        finally:
            exc.close()


def run(args: argparse.Namespace) -> int:
    token = args.token or os.environ.get("JIHAD_GCS_TOKEN", "")
    if not token:
        print(
            "board telemetry gateway: --token or JIHAD_GCS_TOKEN is required",
            file=sys.stderr,
        )
        return 2

    endpoint = f"{args.server.rstrip('/')}/api/gcs/flights/{args.flight_id}/board-telemetry"
    try:
        fd = _open_serial(args.port, args.baud)
    except OSError as exc:
        print(f"board telemetry gateway: cannot open {args.port}: {exc}", file=sys.stderr)
        return 2

    decoder = bridge_v1.BridgeStreamDecoder()
    poller = select.poll()
    poller.register(fd, select.POLLIN | select.POLLERR | select.POLLHUP)
    forwarded = 0
    rejected = 0
    invalid = 0
    pending: list[bytes] = []
    last_report = time.monotonic()
    last_flush = last_report

    def flush_pending() -> int | None:
        nonlocal forwarded, rejected, last_flush
        if not pending:
            return None
        frame_count = len(pending)
        status = _post_frames(endpoint, token, pending, args.http_timeout)
        pending.clear()
        last_flush = time.monotonic()
        if 200 <= status < 300:
            forwarded += frame_count
        else:
            rejected += frame_count
            print(
                f"board telemetry gateway: GCS rejected {frame_count} "
                f"NavState frame(s) with HTTP {status}",
                file=sys.stderr,
            )
        return status

    try:
        while True:
            events = poller.poll(min(500, args.batch_latency_ms))
            for _, flags in events:
                if flags & (select.POLLERR | select.POLLHUP):
                    flush_pending()
                    print("board telemetry gateway: serial link closed", file=sys.stderr)
                    return 3
                if not flags & select.POLLIN:
                    continue
                chunk = os.read(fd, 4096)
                for frame in decoder.feed(chunk):
                    probe = bridge_v1.probe_frame(frame)
                    if probe is None or probe.frame_type != bridge_v1.FrameType.NAV_STATE:
                        continue
                    if bridge_v1.decode_nav_state(frame) is None:
                        invalid += 1
                        continue
                    pending.append(frame)
                    reached_batch = len(pending) >= args.batch_frames
                    reached_limit = (
                        args.max_frames > 0 and forwarded + len(pending) >= args.max_frames
                    )
                    if reached_batch or reached_limit:
                        status = flush_pending()
                        if status in (401, 403, 404):
                            return 4
                        if args.max_frames and forwarded >= args.max_frames:
                            return 0
            now = time.monotonic()
            if pending and (now - last_flush) * 1000 >= args.batch_latency_ms:
                status = flush_pending()
                if status in (401, 403, 404):
                    return 4
                if args.max_frames and forwarded >= args.max_frames:
                    return 0
            if now - last_report >= 5.0:
                print(
                    f"board telemetry gateway: forwarded={forwarded} "
                    f"rejected={rejected} invalid={invalid} "
                    f"discarded_bytes={decoder.discarded_bytes}",
                    file=sys.stderr,
                )
                last_report = now
    except KeyboardInterrupt:
        try:
            flush_pending()
        except (OSError, error.URLError) as exc:
            print(
                f"board telemetry gateway: final flush failed: {exc}",
                file=sys.stderr,
            )
            return 3
        return 0
    except (OSError, error.URLError) as exc:
        print(f"board telemetry gateway: transport failure: {exc}", file=sys.stderr)
        return 3
    finally:
        os.close(fd)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="ground radio TTY, e.g. /dev/ttyUSB0")
    parser.add_argument("--flight-id", required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default="", help="GCS bearer token (or JIHAD_GCS_TOKEN)")
    parser.add_argument("--baud", type=int, choices=sorted(_BAUDS), default=115200)
    parser.add_argument("--http-timeout", type=_positive_float, default=1.0)
    parser.add_argument(
        "--batch-frames",
        type=int,
        choices=range(1, 11),
        default=5,
        metavar="1..10",
        help="NavState frames per bounded REST request",
    )
    parser.add_argument(
        "--batch-latency-ms",
        type=int,
        choices=range(1, 501),
        default=100,
        metavar="1..500",
        help="maximum forwarding latency for a partial batch",
    )
    parser.add_argument(
        "--max-frames",
        type=_nonnegative_int,
        default=0,
        help="0 runs until interrupted",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    return run(_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
