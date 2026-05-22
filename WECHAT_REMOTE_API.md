# WeChat Mini Program Remote API

This project now exposes a small HTTP API from `aquaponics_qt_ui.py` for remote viewing and relay control.

## Runtime

By default, the API starts with the Qt app and binds to the Raspberry Pi Tailscale IPv4 address:

```text
http://<raspberry-pi-tailscale-ip>:8765
```

The app logs the actual URL and token on startup:

```text
远程 API 已启动：http://100.x.y.z:8765
远程 API Token：...
```

Optional `.env` settings:

```bash
AQUA_REMOTE_API_ENABLE=1
AQUA_REMOTE_API_HOST=100.94.6.102
AQUA_REMOTE_API_PORT=8765
AQUA_REMOTE_API_TOKEN=replace-with-a-long-random-token
```

For a production WeChat Mini Program, direct HTTP and raw Tailscale addresses usually are not accepted by WeChat's request domain rules. The practical production pattern is:

1. Mini Program calls your HTTPS cloud function or HTTPS domain.
2. That backend talks to the Raspberry Pi through Tailscale, a tunnel, or another private link.
3. The backend forwards only the allowed API actions.

For development tools, LAN/Tailscale HTTP can be used when domain checks are disabled.

## Authentication

Send the token in either header:

```text
Authorization: Bearer <token>
```

or:

```text
X-Aqua-Token: <token>
```

## Endpoints

### `GET /api/health`

Checks whether the service is alive.

### `GET /api/status`

Returns current sensor values, relay state, system status, and serial ports.

### `GET /api/readings?limit=300`

Returns recent local SQLite readings.

### `GET /api/camera/snapshot`

Returns the latest camera JPEG snapshot if available.

### `POST /api/relay`

Body:

```json
{
  "channel": 1,
  "state": true
}
```

Accepted channels are `1` through `8`.

### `POST /api/relays/all-off`

Turns all relay channels off.

## WeChat Request Example

```js
wx.request({
  url: 'https://your-domain.example.com/api/status',
  method: 'GET',
  header: {
    Authorization: 'Bearer ' + token
  },
  success(res) {
    console.log(res.data)
  }
})
```

Relay control:

```js
wx.request({
  url: 'https://your-domain.example.com/api/relay',
  method: 'POST',
  header: {
    Authorization: 'Bearer ' + token,
    'Content-Type': 'application/json'
  },
  data: {
    channel: 1,
    state: true
  }
})
```

