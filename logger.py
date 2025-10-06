#!/usr/bin/env python3
"""
Volume Level Logger
Continuously monitors audio stream and logs volume levels to SQLite database
"""

import subprocess
import numpy as np
import sqlite3
import threading
import time
import argparse
import signal
import sys
from datetime import datetime
import os

class VolumeLogger:
    def __init__(self, stream_url, db_path="volume_log.db", 
                 log_interval=0.1, volume_boost=1.0, batch_size=100):
        """
        Initialize the volume logger
        
        Args:
            stream_url: go2rtc stream URL
            db_path: Path to SQLite database file
            log_interval: How often to log volume (seconds)
            volume_boost: Multiplier for audio volume
            batch_size: Number of records to batch before writing to DB
        """
        self.stream_url = stream_url
        self.db_path = db_path
        self.log_interval = log_interval
        self.volume_boost = volume_boost
        self.batch_size = batch_size
        
        # Audio processing settings
        self.sample_rate = 44100
        self.samples_per_log = int(self.sample_rate * self.log_interval)
        
        # Database and batching
        self.batch_buffer = []
        self.db_lock = threading.Lock()
        
        # Control
        self.running = False
        self.monitor_thread = None
        
        # Initialize database
        self.init_database()
    
    def init_database(self):
        """Initialize SQLite database with volume_logs table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS volume_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                datetime_str TEXT NOT NULL,
                volume_db REAL NOT NULL,
                volume_rms REAL NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Create index for faster queries
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_timestamp 
            ON volume_logs(timestamp)
        ''')
        
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_datetime 
            ON volume_logs(datetime_str)
        ''')
        
        conn.commit()
        conn.close()
        
        print(f"Database initialized: {self.db_path}")
    
    def calculate_volume_metrics(self, audio_chunk):
        """Calculate RMS and dB levels from audio chunk"""
        if len(audio_chunk) == 0:
            return -100.0, 0.0
        
        # Apply volume boost
        if self.volume_boost != 1.0:
            audio_chunk = audio_chunk * self.volume_boost
            audio_chunk = np.clip(audio_chunk, -32767, 32767)
        
        # Calculate RMS
        rms = np.sqrt(np.mean(np.square(audio_chunk.astype(np.float32))))
        
        if rms == 0:
            return -100.0, 0.0
        
        # Convert to dB (reference is max 16-bit value)
        db_level = 20 * np.log10(rms / 32767.0)
        
        return db_level, rms
    
    def log_volume_batch(self):
        """Write batched volume data to database"""
        if not self.batch_buffer:
            return
        
        with self.db_lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.executemany('''
                INSERT INTO volume_logs (timestamp, datetime_str, volume_db, volume_rms)
                VALUES (?, ?, ?, ?)
            ''', self.batch_buffer)
            
            conn.commit()
            conn.close()
            
            print(f"Logged {len(self.batch_buffer)} volume measurements")
            self.batch_buffer.clear()
    
    def add_volume_measurement(self, timestamp, volume_db, volume_rms):
        """Add volume measurement to batch buffer"""
        datetime_str = timestamp.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]  # millisecond precision
        
        self.batch_buffer.append((
            timestamp.timestamp(),
            datetime_str,
            volume_db,
            volume_rms
        ))
        
        # Write batch when full
        if len(self.batch_buffer) >= self.batch_size:
            self.log_volume_batch()
    
    def monitor_stream(self):
        """Monitor the audio stream and log volume levels"""
        print(f"Monitoring stream: {self.stream_url}")
        print(f"Log interval: {self.log_interval}s")
        print(f"Volume boost: {self.volume_boost}x")
        print(f"Database: {self.db_path}")
        print(f"Batch size: {self.batch_size} records")
        
        # Create ffmpeg process to read audio stream
        cmd = [
            'ffmpeg',
            '-i', self.stream_url,
            '-vn',  # No video
            '-acodec', 'pcm_s16le',
            '-ar', str(self.sample_rate),
            '-ac', '1',  # Mono
            '-f', 's16le',  # Raw 16-bit output
            'pipe:1'
        ]
        
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL
        )
        
        bytes_per_sample = 2  # 16-bit = 2 bytes
        bytes_per_log = self.samples_per_log * bytes_per_sample
        
        try:
            while self.running:
                # Read audio chunk for this log interval
                audio_data = process.stdout.read(bytes_per_log)
                
                if len(audio_data) < bytes_per_log:
                    print("Stream ended or error occurred")
                    break
                
                # Convert to numpy array
                audio_array = np.frombuffer(audio_data, dtype=np.int16)
                
                # Calculate volume metrics
                volume_db, volume_rms = self.calculate_volume_metrics(audio_array)
                
                # Log to database
                timestamp = datetime.now()
                self.add_volume_measurement(timestamp, volume_db, volume_rms)
                
                # Print current level (optional, comment out for less output)
                if len(self.batch_buffer) % 50 == 0:  # Print every 5 seconds at 0.1s intervals
                    print(f"{timestamp.strftime('%H:%M:%S')} - Volume: {volume_db:.1f}dB (RMS: {volume_rms:.0f})")
                
        except KeyboardInterrupt:
            pass
        except Exception as e:
            print(f"Error in monitor_stream: {e}")
        finally:
            process.terminate()
            process.wait()
            
            # Write any remaining batch data
            if self.batch_buffer:
                self.log_volume_batch()
    
    def start(self):
        """Start monitoring the stream"""
        self.running = True
        self.monitor_thread = threading.Thread(target=self.monitor_stream)
        self.monitor_thread.start()
        
        print("Volume logger started. Press Ctrl+C to stop.")
        
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopping logger...")
            self.stop()
    
    def stop(self):
        """Stop monitoring"""
        self.running = False
        
        if self.monitor_thread:
            self.monitor_thread.join()
        
        # Final batch write
        if self.batch_buffer:
            self.log_volume_batch()
        
        print("Logger stopped.")
    
    def get_stats(self):
        """Get statistics from the database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Basic stats
        cursor.execute('SELECT COUNT(*) FROM volume_logs')
        total_records = cursor.fetchone()[0]
        
        if total_records == 0:
            print("No data in database yet.")
            conn.close()
            return
        
        cursor.execute('''
            SELECT 
                MIN(volume_db) as min_db,
                MAX(volume_db) as max_db,
                AVG(volume_db) as avg_db,
                MIN(datetime_str) as first_record,
                MAX(datetime_str) as last_record
            FROM volume_logs
        ''')
        
        stats = cursor.fetchone()
        
        print(f"\nDatabase Statistics:")
        print(f"Total records: {total_records:,}")
        print(f"Volume range: {stats[0]:.1f}dB to {stats[1]:.1f}dB")
        print(f"Average volume: {stats[2]:.1f}dB")
        print(f"First record: {stats[3]}")
        print(f"Last record: {stats[4]}")
        
        # Recent activity (last hour)
        cursor.execute('''
            SELECT COUNT(*), AVG(volume_db), MAX(volume_db)
            FROM volume_logs 
            WHERE timestamp > ? 
        ''', (time.time() - 3600,))
        
        recent = cursor.fetchone()
        if recent[0] > 0:
            print(f"\nLast hour:")
            print(f"Records: {recent[0]:,}")
            print(f"Average: {recent[1]:.1f}dB")
            print(f"Peak: {recent[2]:.1f}dB")
        
        conn.close()

def signal_handler(signum, frame):
    """Handle Ctrl+C gracefully"""
    print("\nReceived interrupt signal. Stopping...")
    sys.exit(0)

def main():
    parser = argparse.ArgumentParser(description='Log volume levels from go2rtc stream to SQLite')
    parser.add_argument('stream_url', help='go2rtc stream URL')
    parser.add_argument('--database', '-db', default='volume_log.db',
                      help='SQLite database file (default: volume_log.db)')
    parser.add_argument('--interval', '-i', type=float, default=0.1,
                      help='Log interval in seconds (default: 0.1)')
    parser.add_argument('--volume-boost', '-v', type=float, default=1.0,
                      help='Volume boost multiplier (default: 1.0)')
    parser.add_argument('--batch-size', '-b', type=int, default=100,
                      help='Database batch size (default: 100)')
    parser.add_argument('--stats', '-s', action='store_true',
                      help='Show database statistics and exit')
    
    args = parser.parse_args()
    
    # Setup signal handler
    signal.signal(signal.SIGINT, signal_handler)
    
    # Create logger instance
    logger = VolumeLogger(
        stream_url=args.stream_url,
        db_path=args.database,
        log_interval=args.interval,
        volume_boost=args.volume_boost,
        batch_size=args.batch_size
    )
    
    if args.stats:
        logger.get_stats()
        return
    
    # Start logging
    logger.start()

if __name__ == "__main__":
    main()