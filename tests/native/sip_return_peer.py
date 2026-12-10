"""Loopback caller for incoming SIP early media and post-answer audio checks."""

import json
import math
import re
import select
import socket
import struct
import time
from pathlib import Path
from uuid import uuid4


def headers(message):
    return {key.lower(): value.strip() for key, value in
            (line.split(":", 1) for line in message.split("\r\n\r\n", 1)[0].split("\r\n")[1:] if ":" in line)}


def decode_alaw(value):
    value ^= 0x55
    magnitude, segment = (value & 15) << 4, (value & 0x70) >> 4
    magnitude = magnitude + 8 if segment == 0 else (magnitude + 0x108) << (segment - 1)
    return magnitude if value & 0x80 else -magnitude


def tone_ratio(samples):
    if len(samples) < 800:
        return 0
    energy = sum(value * value for value in samples)
    if not energy:
        return 0
    real = sum(value * math.cos(2 * math.pi * 425 * index / 8000) for index, value in enumerate(samples))
    imag = sum(value * math.sin(2 * math.pi * 425 * index / 8000) for index, value in enumerate(samples))
    return 2 * (real * real + imag * imag) / (len(samples) * energy)


def run():
    sip, rtp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sip.bind(("127.0.0.1", 5072))
    rtp.bind(("127.0.0.1", 0))
    ident = uuid4().hex + "@127.0.0.1"
    sender = f"<sip:79990000101@127.0.0.1:5072>;tag={uuid4().hex}"
    target = "<sip:9990000101@127.0.0.1:5060>"
    body = ("v=0\r\no=fixture 1 1 IN IP4 127.0.0.1\r\ns=return-fixture\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
            f"m=audio {rtp.getsockname()[1]} RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\na=sendrecv\r\n")
    invite = ("INVITE sip:9990000101@127.0.0.1:5060 SIP/2.0\r\n"
              f"Via: SIP/2.0/UDP 127.0.0.1:5072;branch=z9hG4bK{uuid4().hex};rport\r\n"
              f"From: {sender}\r\nTo: {target}\r\nCall-ID: {ident}\r\nCSeq: 1 INVITE\r\n"
              "Contact: <sip:caller@127.0.0.1:5072>\r\nMax-Forwards: 70\r\nContent-Type: application/sdp\r\n"
              f"Content-Length: {len(body)}\r\n\r\n{body}")
    state = {"codes": [], "answered": False, "early_rtp": 0, "early_ring_ratio": 0,
             "voice_rtp": 0, "voice_energy": 0, "voice_ring_ratio": 0, "ended": False}
    early, voice, remote = [], [], None
    sequence, timestamp, next_send = 1, 10000, 0
    saved_at = 0

    def save():
        nonlocal saved_at
        state["early_ring_ratio"] = round(tone_ratio(early), 4)
        state["voice_ring_ratio"] = round(tone_ratio(voice), 4)
        state["voice_energy"] = int(sum(value * value for value in voice) / max(1, len(voice)))
        path = Path("/tmp/return-peer-state.json")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state))
        temporary.replace(path)
        saved_at = time.monotonic()

    sip.sendto(invite.encode(), ("127.0.0.1", 5060))
    deadline = time.monotonic() + 40
    save()
    while not state["ended"] and time.monotonic() < deadline:
        ready, _, _ = select.select([sip, rtp], [], [], .01)
        for stream in ready:
            raw, address = stream.recvfrom(65536)
            if stream == sip:
                message = raw.decode("utf-8", "replace")
                fields = headers(message)
                if message.startswith("SIP/2.0"):
                    code = int(message.split()[1])
                    if code not in state["codes"]:
                        state["codes"].append(code)
                    if "m=audio" in message:
                        remote = (re.search(r"c=IN IP4 ([0-9.]+)", message).group(1),
                                  int(re.search(r"m=audio (\d+)", message).group(1)))
                    if code == 200 and fields.get("cseq", "").endswith("INVITE"):
                        state["answered"] = True
                        request_uri = re.search(r"<([^>]+)>", fields["contact"]).group(1)
                        ack = (f"ACK {request_uri} SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1:5072;branch=z9hG4bK{uuid4().hex}\r\n"
                               f"From: {sender}\r\nTo: {fields['to']}\r\nCall-ID: {ident}\r\nCSeq: 1 ACK\r\n"
                               "Max-Forwards: 70\r\nContent-Length: 0\r\n\r\n")
                        sip.sendto(ack.encode(), address)
                    elif code >= 400:
                        state["ended"] = True
                elif message.startswith("BYE "):
                    answer = (f"SIP/2.0 200 OK\r\nVia: {fields['via']}\r\nFrom: {fields['from']}\r\nTo: {fields['to']}\r\n"
                              f"Call-ID: {ident}\r\nCSeq: {fields['cseq']}\r\nContent-Length: 0\r\n\r\n")
                    sip.sendto(answer.encode(), address)
                    state["ended"] = True
                save()
            elif len(raw) > 12 and raw[1] & 127 == 8:
                samples = [decode_alaw(value) for value in raw[12 + (raw[0] & 15) * 4:]]
                if state["answered"]:
                    state["voice_rtp"] += 1
                    if len(voice) < 8000:
                        voice.extend(samples)
                else:
                    state["early_rtp"] += 1
                    if len(early) < 6000:
                        early.extend(samples)
        if remote and state["answered"] and time.monotonic() >= next_send:
            # A non-silent 500 Hz customer tone must replace server ringback.
            samples = bytes([0xD5, 0xF5, 0xE5, 0x95, 0x85, 0xB5, 0xA5, 0xB5,
                             0xD5, 0x75, 0x65, 0x15, 0x05, 0x35, 0x25, 0x35]) * 10
            rtp.sendto(struct.pack("!BBHII", 0x80, 8, sequence, timestamp, 7161) + samples, remote)
            sequence, timestamp = (sequence + 1) % 65536, timestamp + 160
            next_send = time.monotonic() + .02
        if time.monotonic() - saved_at > .2:
            save()
    save()
    sip.close()
    rtp.close()


if __name__ == "__main__":
    run()
