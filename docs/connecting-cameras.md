# Connecting cameras: CCTV, NVR/DVR channels and phones

Every camera is a single **stream URL** that the store's edge box opens with FFmpeg/OpenCV. Allowed schemes are
`rtsp://`, `rtsps://`, `rtmp://`, `http(s)://` (MJPEG), `file://` and `sim://`. In the web app, go to
**Cameras → Add camera** and choose a source. The dialog builds the URL from a few fields, lets you **test
the stream** through the edge box (resolution, fps, codec and a snapshot), and stores the URL encrypted.
After that, credentials are only ever shown masked (`rtsp://admin:***@…`). To change the URL later, use
**Edit camera → New stream URL**.

Choose where to put the camera with [`camera-placement-guide.md`](camera-placement-guide.md).

## CCTV / IP cameras and NVR/DVR channels (RTSP)

Pick the brand, then enter the IP address, the RTSP port (default 554), the username, the password, the
channel and the stream. For an NVR or DVR, use the recorder's IP and the camera's **channel number** on the
recorder (D1 = 1). A single camera uses channel 1.

| Brand (preset) | Main stream path | Sub-stream path | Notes |
| --- | --- | --- | --- |
| Hikvision / HiLook | `/Streaming/Channels/{ch}01` | `/Streaming/Channels/{ch}02` | Channel 12 → `1201`. RTSP is on by default. |
| Dahua / Amcrest / IMOU | `/cam/realmonitor?channel={ch}&subtype=0` | `…&subtype=1` | Older IMOU models use the safety code on the label as the `admin` password. |
| Uniview (UNV) | `/unicast/c{ch}/s0/live` | `/unicast/c{ch}/s1/live` | |
| Reolink | `/h264Preview_{ch:02}_main` | `/h264Preview_{ch:02}_sub` | Turn on RTSP in the network/port settings first. Some 4K models stream H.265 on the main stream (`h265Preview_01_main`); use the sub-stream. |
| TP-Link Tapo / VIGI | `/stream1` | `/stream2` | Tapo: create a *camera account* (Tapo app → camera → Settings → Advanced settings → Camera account). |
| EZVIZ | `/h264/ch{ch}/main/av_stream` | `/h264/ch{ch}/sub/av_stream` | User `admin`; the password is the 6-letter verification code on the label. Newer firmware needs RTSP turned on in the app. |
| Other brands | ONVIF discovery, or **Custom URL** | | Discovery runs on the edge box (WS-Discovery multicast on the store LAN). |

A full URL looks like `rtsp://admin:PASSWORD@192.168.1.64:554/Streaming/Channels/102`. The dialog URL-encodes
special characters in the password.

**Use the sub-stream for analysis.** The detector scales whole frames down to about 560 px anyway, so a
640–720 px sub-stream gives almost the same detections as the main stream. Decoding it costs a fraction of the
CPU, which matters a lot on a CPU-only edge box or laptop. Use the main stream when the sub-stream is narrower
than 640 px. The uniform/role and re-ID crops are cut from the frame as received, so they get too small below
that width. Also use the main stream when a pilot shows that phone use is missed at a distance. Set the sub-stream to **H.264** (H.265 also works but decodes more slowly), with a keyframe
interval of 2 s or less and 10–15 fps.

## Phone as a camera (handphone)

The phone and the edge box must be on the **same Wi-Fi/LAN**. Keep the phone on a charger with the screen on
(turn off battery saver for the app), use landscape orientation, and mount it high (2.5–3 m) looking down at
the area. A café Wi-Fi that customers also use exposes the stream to them, so set a login in the app or put the
phone on a staff network.

**a) The phone serves video over HTTP (Android apps).** This is the easiest option.

| App | Stream URL | Notes |
| --- | --- | --- |
| IP Webcam (Android) | `http://PHONE_IP:8080/video` | Tap **Start server**; the IP is shown on screen. Optional login → `http://user:pass@PHONE_IP:8080/video`. |
| DroidCam (Android, iPhone) | `http://PHONE_IP:4747/video` | Serves one viewer at a time: close the DroidCam PC client and browser tabs. |

**b) The phone pushes to the store's media server (Android or iPhone).** This is the most reliable option.
Use [Larix Broadcaster](https://softvelum.com/larix/), or any app that publishes RTSP or RTMP. The phone
publishes to MediaMTX, and the edge reads the stream back from MediaMTX:

| | URL |
| --- | --- |
| Publish URL in the phone app (RTSP) | `rtsp://<LAN IP of the computer running MediaMTX>:8554/<name>` |
| …or RTMP | `rtmp://<LAN IP>:1935/<name>` (apps that ask for server + stream key: `rtmp://<LAN IP>:1935` + `<name>`) |
| Camera stream URL (what the edge reads) | `rtsp://mediamtx:8554/<name>` in the Docker demo, `rtsp://127.0.0.1:8554/<name>` on an edge box that runs MediaMTX itself |

The dialog derives `<name>` from the camera name (for example `kasir-depan`) and shows all three URLs with copy
buttons. The phone needs the computer's **LAN IP**, not `localhost`. On Windows, run `ipconfig` and use the
Wi-Fi adapter's IPv4 address. In Larix, go to Settings → Connections → New connection, paste the RTSP URL, and
set video to H.264 at 1280×720. Then tap the red button and press **Test stream** in the web app.

## Video files (testing)

`file:///media/<name>`: the demo edge containers mount the repository's `./data` folder read-only at `/media`.
For example, `file:///media/vtest.avi`. The file loops endlessly. MP4 (H.264) works best.

## MediaMTX (`infra/mediamtx/mediamtx.yml`)

- MediaMTX runs with the `demo`, `edge` and `edge-file` compose profiles. To run it alone, use
  `docker compose --profile edge up -d mediamtx`.
- It listens on host ports 8554 (RTSP) and 1935 (RTMP) on every interface, so phones on the LAN can publish.
  8888 (HLS), 8889 (WebRTC) and 9997 (API, which also answers only from inside the container) listen on
  127.0.0.1, this computer only
- Any path accepts one publisher (`all_others: source: publisher`). This config allows anyone on the LAN to
  publish and read. To require a login, add `authInternalUsers`.
- To relay a CCTV camera through MediaMTX (one connection to the camera, local recording), add a path with
  `source: rtsp://…` and use `rtsp://mediamtx:8554/<path>` as the camera's stream URL.
- Everything published is recorded to the `recordings` volume and deleted after 14 days (`recordDeleteAfter`).
  Set `record: no` on a path to skip recording.
- `docker compose --profile edge-file up -d` also loops `./data/${CAMERA_FILE:-sample.mp4}` into
  `rtsp://mediamtx:8554/demo`.
- **Production edge box** (`deploy/edge-box`, host networking): add a path per phone, or an
  `all_others: {source: publisher}` entry, to `deploy/edge-box/mediamtx.yml`. Cameras then read
  `rtsp://127.0.0.1:8554/<name>`.

## Network notes

- **Docker Desktop:** the edge containers can reach LAN IPs (cameras, NVRs, phones) through NAT. ONVIF
  discovery (multicast) does not cross that NAT, so add cameras by brand preset or URL. On a Linux edge box
  with `network_mode: host`, discovery works.
- **Windows firewall:** phones reach MediaMTX through the published ports 8554 and 1935. Set the Wi-Fi profile to
  *Private* and allow Docker Desktop (`com.docker.backend`) when Windows asks.
- **RTSP over TCP:** the edge always uses TCP (`rtsp_transport=tcp`), which works through NAT and Wi-Fi. If a
  publishing app offers a choice, pick TCP as well.
- **Codecs:** H.264 is the safest choice. MJPEG over HTTP (phone apps) works but uses more Wi-Fi bandwidth.
- **Troubleshooting:** use **Test stream** in the dialog, or run `python -m edge_agent probe <url>` on the
  edge box. "Cannot open stream" means a wrong path or credentials, RTSP turned off on the camera, a different
  subnet, or a phone that is not streaming yet.
- **The demo seed** (`seed-demo`, which runs on every `docker compose --profile demo up`) never resets a camera
  that you switched to a real CCTV or a phone. Only `seed-demo --reset` restores the simulator cameras.
