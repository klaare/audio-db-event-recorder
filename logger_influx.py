#!/usr/bin/env python3
"""
Logger that writes audio volume metrics to InfluxDB for Grafana.

Reads InfluxDB configuration from `influx_config.json` in the same directory.
Logs every `log_interval` seconds (default 0.1s) the RMS, peak RMS and dB level.
"""

import subprocess
import numpy as np
import threading
import time
import signal
import sys
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

# Try v2 client (influxdb-client)
try:
    from influxdb_client import InfluxDBClient as InfluxDBClientV2, Point, WritePrecision
    from influxdb_client.client.write_api import SYNCHRONOUS
except Exception:
    InfluxDBClientV2 = None

# Try v1 client (influxdb)
try:
    from influxdb import InfluxDBClient as InfluxDBClientV1
except Exception:
    InfluxDBClientV1 = None


DEFAULT_CONFIG_FILE = Path(__file__).with_name('influx_config.json')


class InfluxVolumeLogger:
    def __init__(self, stream_url, config_path=None, log_interval=0.1, volume_boost=1.0):
        self.stream_url = stream_url
        self.log_interval = log_interval
        self.volume_boost = volume_boost

        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_FILE
        self.config = self.load_config()

        # Select client mode based on config keys
        # Prefer v2 (token + bucket + org) when present, otherwise fall back to v1 (username/password/database)
        if 'token' in self.config or ('bucket' in self.config and 'org' in self.config):
            if InfluxDBClientV2 is None:
                raise RuntimeError('InfluxDB v2 client not installed. Install with `pip install influxdb-client`')
            self.mode = 'v2'
            self.client = InfluxDBClientV2(url=self.config['url'], token=self.config.get('token', ''), org=self.config.get('org', ''))
            self.write_api = self.client.write_api(write_options=SYNCHRONOUS)
            # quick connectivity check (ping)
            try:
                health = self.client.health()
                if health.status != 'pass' and health.status != 'pass':
                    print(f"Warning: InfluxDB v2 health status: {health.status}")
            except Exception as e:
                print(f"Warning: could not check InfluxDB v2 health: {e}")
        elif all(k in self.config for k in ('username', 'password', 'database')):
            if InfluxDBClientV1 is None:
                raise RuntimeError('InfluxDB v1 client not installed. Install with `pip install influxdb`')
            self.mode = 'v1'
            # Parse host/port from URL
            parsed = urlparse(self.config['url'])
            host = parsed.hostname or 'localhost'
            port = parsed.port or 8086
            self.client = InfluxDBClientV1(host=host, port=port, username=self.config['username'], password=self.config['password'], database=self.config['database'])
            self.write_api = None
            # quick connectivity check for v1 ping
            try:
                if hasattr(self.client, 'ping'):
                    self.client.ping()
            except Exception as e:
                print(f"Warning: could not contact InfluxDB v1 at {host}:{port} - {e}")
        else:
            raise KeyError('Config must contain either token/org/bucket (v2) or username/password/database (v1)')

        self.sample_rate = 44100
        self.samples_per_log = int(self.sample_rate * self.log_interval)

        self.running = False
        self.monitor_thread = None

    def load_config(self):
        if not self.config_path.exists():
            raise FileNotFoundError(f'Config file not found: {self.config_path}')

        with open(self.config_path, 'r') as f:
            cfg = json.load(f)

        # Basic validation and defaults
        if 'url' not in cfg:
            raise KeyError('Missing required config key: url')

        # measurement required for both modes
        if 'measurement' not in cfg:
            raise KeyError('Missing required config key: measurement')

        # Accept either InfluxDB v2 (token + bucket + org) or v1 (username + password + database)
        has_v2 = ('token' in cfg) or ('bucket' in cfg and 'org' in cfg)
        has_v1 = all(k in cfg for k in ('username', 'password', 'database'))

        if not (has_v2 or has_v1):
            raise KeyError('Config must include either v2 keys (token/bucket/org) or v1 keys (username/password/database)')

        cfg.setdefault('precision', 'ms')
        cfg.setdefault('write_batch_size', 200)

        return cfg

    def calculate_metrics(self, audio_chunk):
        if len(audio_chunk) == 0:
            return -100.0, 0.0, 0.0

        if self.volume_boost != 1.0:
            audio_chunk = audio_chunk * self.volume_boost
            audio_chunk = np.clip(audio_chunk, -32767, 32767)

        audio_f = audio_chunk.astype(np.float32)
        rms = np.sqrt(np.mean(np.square(audio_f)))
        peak = np.max(np.abs(audio_f))

        if rms == 0:
            db = -100.0
        else:
            db = 20 * np.log10(rms / 32767.0)

        return db, rms, peak

    def write_point(self, timestamp, db, rms, peak):
        # timestamp: datetime
        # For v2 client we use Point; for v1 we prepare JSON directly
        if getattr(self, 'mode', None) == 'v2':
            p = Point(self.config['measurement'])
            p.field('db', float(db))
            p.field('rms', float(rms))
            p.field('peak', float(peak))

        # Use the provided precision
        precision = self.config.get('precision', 'ms')

        if getattr(self, 'mode', None) == 'v2':
            # Map precision string to WritePrecision enum when available
            try:
                if precision == 'ns':
                    wp = WritePrecision.NS
                elif precision == 'us':
                    wp = WritePrecision.US
                elif precision == 's':
                    wp = WritePrecision.S
                else:
                    wp = WritePrecision.MS
            except Exception:
                wp = None

            # Attach timestamp to point and write
            if wp is not None:
                p.time(timestamp, wp)
                self.write_api.write(bucket=self.config['bucket'], org=self.config['org'], record=p)
            else:
                self.write_api.write(bucket=self.config['bucket'], org=self.config['org'], record=p, write_precision=precision)

        elif getattr(self, 'mode', None) == 'v1':
            # For InfluxDB v1, build line-protocol-like JSON point and use write_points
            # time in milliseconds
            ts_ms = int(timestamp.timestamp() * 1000)
            point = {
                'measurement': self.config['measurement'],
                'time': ts_ms,
                'fields': {
                    'db': float(db),
                    'rms': float(rms),
                    'peak': float(peak)
                }
            }
            # write_points accepts a list
            # use time_precision='ms' to match ms timestamps
            self.client.write_points([point], time_precision='ms', database=self.config['database'])
        else:
            raise RuntimeError('Unknown InfluxDB client mode')

    def monitor_stream(self):
        print(f"Monitoring stream: {self.stream_url}")
        if getattr(self, 'mode', None) == 'v2':
            print(f"Logging to InfluxDB v2: {self.config.get('url')} bucket={self.config.get('bucket')}")
        else:
            print(f"Logging to InfluxDB v1: {self.config.get('url')} database={self.config.get('database')}")

        cmd = [
            'ffmpeg',
            '-i', self.stream_url,
            '-vn',
            '-acodec', 'pcm_s16le',
            '-ar', str(self.sample_rate),
            '-ac', '1',
            '-f', 's16le',
            'pipe:1'
        ]

        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        bytes_per_sample = 2
        bytes_per_log = self.samples_per_log * bytes_per_sample

        try:
            while self.running:
                audio_data = process.stdout.read(bytes_per_log)
                if len(audio_data) < bytes_per_log:
                    print('Stream ended or short read')
                    break

                audio_array = np.frombuffer(audio_data, dtype=np.int16)
                db, rms, peak = self.calculate_metrics(audio_array)

                timestamp = datetime.now()
                # Write immediately; using synchronous writes to keep timing predictable
                try:
                    self.write_point(timestamp, db, rms, peak)
                except Exception as e:
                    print(f'Influx write error: {e}')

                # Minimal printing for progress
                print(f"{timestamp.strftime('%H:%M:%S.%f')[:-3]} - db={db:.1f} rms={rms:.0f} peak={peak:.0f}")

        except KeyboardInterrupt:
            pass
        finally:
            process.terminate()
            process.wait()

    def start(self):
        self.running = True
        self.monitor_thread = threading.Thread(target=self.monitor_stream)
        self.monitor_thread.start()

        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print('\nStopping...')
            self.stop()

    def stop(self):
        self.running = False
        if self.monitor_thread:
            self.monitor_thread.join()
        if self.client:
            self.client.close()

    def test_write(self):
        """Perform a single test write to verify connectivity and write permission."""
        ts = datetime.now()
        db = -1.0
        rms = 0.0
        peak = 0.0

        try:
            self.write_point(ts, db, rms, peak)
            print('Test write succeeded')
        except Exception as e:
            print(f'Test write failed: {e}')


def signal_handler(sig, frame):
    print('Received interrupt; exiting')
    sys.exit(0)


def main():
    import argparse

    parser = argparse.ArgumentParser(description='Log audio volume to InfluxDB')
    parser.add_argument('stream_url', help='Input stream URL (go2rtc or file)')
    parser.add_argument('--config', '-c', help='Path to influx_config.json', default=str(DEFAULT_CONFIG_FILE))
    parser.add_argument('--interval', '-i', type=float, default=0.1, help='Log interval seconds (default 0.1)')
    parser.add_argument('--volume-boost', '-v', type=float, default=1.0, help='Volume boost multiplier')
    parser.add_argument('--test-write', action='store_true', help='Perform single test write and exit')

    args = parser.parse_args()

    signal.signal(signal.SIGINT, signal_handler)

    logger = InfluxVolumeLogger(stream_url=args.stream_url, config_path=args.config, log_interval=args.interval, volume_boost=args.volume_boost)
    if args.test_write:
        logger.test_write()
        return

    logger.start()


if __name__ == '__main__':
    main()
