**InfluxDB Logger**

- **Purpose**: `logger_influx.py` reads an audio stream (via `ffmpeg`) and writes `db`, `rms`, and `peak` fields to InfluxDB every 100ms (configurable).
- **Config**: Edit `influx_config.json`.
  - For InfluxDB v2: provide `url`, `token`, `org`, `bucket`, `measurement`.
  - For InfluxDB v1 (legacy): provide `url`, `username`, `password`, `database`, `measurement`.
- **Dependencies**:
  - Python 3.8+
  - `numpy`
  - `influxdb-client` (for InfluxDB v2) or `influxdb` (for v1)
  **InfluxDB Logger**

  - **Purpose**: `logger_influx.py` reads an audio stream (via `ffmpeg`) and writes `db`, `rms`, and `peak` fields to InfluxDB every 100ms (configurable).
  - **Config**: Edit `influx_config.json`.
    - For InfluxDB v2: provide `url`, `token`, `org`, `bucket`, `measurement`.
    - For InfluxDB v1 (legacy): provide `url`, `username`, `password`, `database`, `measurement`.
  - **Dependencies**:
    - Python 3.8+
    - `numpy`
    - `influxdb-client` (for InfluxDB v2) or `influxdb` (for v1)
    - `ffmpeg` on PATH

   - **Install Python deps**:

  ```bash
  python -m pip install numpy influxdb-client
  # or for InfluxDB v1 support:
  python -m pip install influxdb
  ```

   - **Run**:

  ```bash
  python logger_influx.py <stream_url> --config influx_config.json
  ```

  - **Grafana**: Add InfluxDB v2 data source pointing to the same `url`/`org` and set the `bucket`. Use measurement name from `influx_config.json`.


  If you see a 404 when writing, verify which Influx version you are running and that your `url` and credentials match.

   - Quick endpoint check (InfluxDB v1):

  ```bash
  curl -v http://localhost:8086/ping
  ```

   - Quick endpoint check (InfluxDB v2):

  ```bash
  curl -v http://localhost:8086/health
  ```

  If you only have username/password and the v1 `/ping` endpoint works, update `influx_config.json` to use `username`, `password`, and `database`.
- **Install Python deps**:
```bash
python -m pip install numpy influxdb-client
```

- **Run**:
```bash
python logger_influx.py <stream_url> --config influx_config.json
```

- **Grafana**: Add InfluxDB v2 data source pointing to the same `url`/`org` and set the `bucket`. Use measurement name from `influx_config.json`.

If you see a 404 when writing, verify which Influx version you are running and that your `url` and credentials match:

- Quick endpoint check (InfluxDB v1):
```bash
curl -v http://localhost:8086/ping
```
- Quick endpoint check (InfluxDB v2):
```bash
curl -v http://localhost:8086/health
```

If you only have username/password and the v1 `/ping` endpoint works, update `influx_config.json` to use `username`, `password`, and `database`.
