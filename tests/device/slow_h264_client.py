#!/usr/bin/env python3
"""An H.264 viewer that acknowledges every frame DELAY seconds late: a viewer that cannot keep up.

  tests/device/slow_h264_client.py http://<ip> PASSWORD SECONDS DELAY

With the test cards at 10 frames per second, DELAY 0.6 lets it take about 6.7 of them per
second (4 unacknowledged frames at most). The KVM's adaptive bit rate should bring the encoder
down to 300 kbit/s and then encode only every 2nd or 3rd frame; read `h264` on the console.
"""
import asyncio, json, struct, sys, time
import aiohttp

HDR = struct.Struct("<BBHHHII")


async def main(base, password, seconds, delay):
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(base, cookie_jar=jar) as http:
        async with http.post("/api/login", json={"password": password}) as r:
            assert r.status == 200, r.status
        ws = await http.ws_connect("/ws", headers={"Origin": base.rstrip("/")}, max_msg_size=0)
        await ws.send_str(json.dumps({"t": "video", "codec": "h264"}))
        frames, keys, gaps, last = 0, 0, 0, None
        pending = []

        async def acker():
            while True:
                if pending and time.monotonic() - pending[0][0] >= delay:
                    _, seq = pending.pop(0)
                    await ws.send_str(json.dumps({"t": "ack", "seq": seq}))
                else:
                    await asyncio.sleep(0.01)

        async def pinger():
            i = 0
            while True:
                await ws.send_str(json.dumps({"t": "ping", "id": i}))
                i += 1
                await asyncio.sleep(1)

        tasks = [asyncio.create_task(acker()), asyncio.create_task(pinger())]
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                msg = await asyncio.wait_for(ws.receive(), timeout=1)
            except asyncio.TimeoutError:
                continue
            if msg.type == aiohttp.WSMsgType.BINARY:
                h = HDR.unpack(msg.data[:16])
                if h[1] in (2, 3):
                    frames += 1
                    keys += h[1] == 2
                    gaps += last is not None and h[5] != last + 1
                    last = h[5]
                    pending.append((time.monotonic(), h[5]))
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break
        for t in tasks:
            t.cancel()
        await ws.close()
        print(f"slow client: {frames} H.264 frames in {seconds} s, {keys} key frames, {gaps} gaps")


asyncio.run(main(sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])))
