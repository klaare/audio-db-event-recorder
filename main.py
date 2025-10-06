#!/usr/bin/env python3
"""
Audio Event Detector and Recorder
Monitors a go2rtc stream and records loud audio events (stomping, knocking)
"""

import subprocess
import numpy as np
import threading
import time
import os
import json
from datetime import datetime, timedelta
from collections import deque
import argparse
import signal
import sys

class AudioEventRecorder:
    def __init__(self, stream_url, threshold_db=-30, min_duration=0.1, 
                 max_gap=5.0, record_padding=2.0, output_dir="recordings",
                 volume_boost=1.0, use_agc=False):
        """
        Initialize the audio event recorder
        
        Args:
            stream_url: go2rtc stream URL
            threshold_db: Volume threshold in dB (e.g., -30dB)
            min_duration: Minimum event duration in seconds
            max_gap: Maximum gap between events to group them (seconds)
            record_padding: Extra seconds to record before/after event
            output_dir: Directory to save recordings
            volume_boost: Multiplier for audio volume (e.g., 2.0 = double volume)
            use_agc: Use automatic gain control to normalize audio levels
        """
        self.stream_url = stream_url
        self.threshold_db = threshold_db
        self.min_duration = min_duration
        self.max_gap = max_gap
        self.record_padding = record_padding
        self.output_dir = output_dir
        self.volume_boost = volume_boost
        self.use_agc = use_agc
        
        # Audio processing settings
        self.sample_rate = 44100
        self.chunk_size = 4096  # samples per chunk
        self.chunk_duration = self.chunk_size / self.sample_rate
        
        # AGC settings
        self.agc_target_level = -20.0  # Target RMS level in dB
        self.agc_gain = 1.0
        self.agc_attack = 0.1
        self.agc_release = 0.3
        
        # Event detection state
        self.events = []
        self.current_event_start = None
        self.last_loud_time = None
        self.audio_buffer = deque(maxlen=int(self.record_padding / self.chunk_duration))
        
        # Recording state
        self.is_recording = False
        self.record_process = None
        self.current_recording_path = None
        
        # Control
        self.running = False
        self.monitor_thread = None
        
        # Setup output directory
        os.makedirs(self.output_dir, exist_ok=True)
        
        # Setup logging
        self.log_file = os.path.join(self.output_dir, "events.json")
        self.load_existing_events()
    
    def load_existing_events(self):
        """Load existing events from log file"""
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r') as f:
                    self.events = json.load(f)
            except:
                self.events = []
        else:
            self.events = []
    
    def save_events(self):
        """Save events to log file"""
        with open(self.log_file, 'w') as f:
            json.dump(self.events, f, indent=2)
    
    def apply_audio_processing(self, audio_array):
        """Apply volume boost and AGC to audio"""
        # Apply volume boost
        if self.volume_boost != 1.0:
            audio_array = audio_array * self.volume_boost
            # Prevent clipping
            audio_array = np.clip(audio_array, -32767, 32767)
        
        # Apply AGC if enabled
        if self.use_agc:
            current_rms = np.sqrt(np.mean(np.square(audio_array.astype(np.float32))))
            if current_rms > 0:
                current_db = 20 * np.log10(current_rms / 32767.0)
                gain_adjustment = self.agc_target_level - current_db
                
                # Smooth gain changes
                target_gain = 10 ** (gain_adjustment / 20.0)
                if target_gain > self.agc_gain:
                    self.agc_gain += (target_gain - self.agc_gain) * self.agc_attack
                else:
                    self.agc_gain += (target_gain - self.agc_gain) * self.agc_release
                
                # Apply gain with limits
                self.agc_gain = np.clip(self.agc_gain, 0.1, 10.0)
                audio_array = audio_array * self.agc_gain
                audio_array = np.clip(audio_array, -32767, 32767)
        
        return audio_array.astype(np.int16)

    def calculate_rms_db(self, audio_chunk):
        """Calculate RMS level in dB from audio chunk"""
        if len(audio_chunk) == 0:
            return -100  # Very quiet
        
        rms = np.sqrt(np.mean(np.square(audio_chunk.astype(np.float32))))
        if rms == 0:
            return -100
        
        # Convert to dB (reference is 1.0 for normalized audio)
        db = 20 * np.log10(rms / 32767.0)  # 16-bit audio max value
        return db
    
    def start_recording(self, event_start_time):
        """Start recording audio to file"""
        if self.is_recording:
            return
            
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.current_recording_path = os.path.join(
            self.output_dir, f"event_{timestamp}.wav"
        )
        
        # Start ffmpeg recording process with volume boost
        volume_filter = f"volume={self.volume_boost}" if self.volume_boost != 1.0 else None
        
        cmd = [
            'ffmpeg',
            '-i', self.stream_url,
            '-vn',  # No video
            '-acodec', 'pcm_s16le',
            '-ar', str(self.sample_rate),
            '-ac', '1',  # Mono
        ]
        
        if volume_filter:
            cmd.extend(['-af', volume_filter])
            
        cmd.extend(['-y', self.current_recording_path])  # Overwrite output file
        
        self.record_process = subprocess.Popen(
            cmd, 
            stdout=subprocess.DEVNULL, 
            stderr=subprocess.DEVNULL
        )
        
        self.is_recording = True
        self.recording_start_time = event_start_time - timedelta(seconds=self.record_padding)
        
        print(f"Started recording: {self.current_recording_path}")
    
    def stop_recording(self, event_end_time):
        """Stop recording and log the event"""
        if not self.is_recording:
            return
            
        # Stop the recording process
        self.record_process.terminate()
        self.record_process.wait()
        
        # Calculate actual recording duration
        recording_end_time = event_end_time + timedelta(seconds=self.record_padding)
        duration = (recording_end_time - self.recording_start_time).total_seconds()
        
        # Log the event
        event_data = {
            "timestamp": event_end_time.isoformat(),
            "recording_start": self.recording_start_time.isoformat(),
            "duration": duration,
            "file": os.path.basename(self.current_recording_path),
            "threshold_db": self.threshold_db
        }
        
        self.events.append(event_data)
        self.save_events()
        
        print(f"Recorded event: {duration:.1f}s -> {event_data['file']}")
        
        # Reset recording state
        self.is_recording = False
        self.record_process = None
        self.current_recording_path = None
    
    def process_audio_chunk(self, audio_data):
        """Process a chunk of audio data for event detection"""
        # Convert bytes to numpy array (16-bit PCM)
        audio_array = np.frombuffer(audio_data, dtype=np.int16)
        
        # Apply audio processing (boost, AGC)
        processed_audio = self.apply_audio_processing(audio_array)
        
        # Calculate volume level from processed audio
        db_level = self.calculate_rms_db(processed_audio)
        
        current_time = datetime.now()
        is_loud = db_level > self.threshold_db
        
        # Store original audio in buffer for recording
        self.audio_buffer.append((current_time, audio_data))
        
        if is_loud:
            self.last_loud_time = current_time
            
            # Start new event if none active
            if self.current_event_start is None:
                self.current_event_start = current_time
                self.start_recording(current_time)
                print(f"Event started at {current_time.strftime('%H:%M:%S')} ({db_level:.1f}dB)")
        
        # Check if we should end the current event
        elif self.current_event_start is not None:
            time_since_loud = (current_time - self.last_loud_time).total_seconds()
            
            if time_since_loud > self.max_gap:
                # Event ended
                event_duration = (self.last_loud_time - self.current_event_start).total_seconds()
                
                if event_duration >= self.min_duration:
                    # Valid event - keep the recording
                    self.stop_recording(self.last_loud_time)
                    print(f"Event ended: {event_duration:.1f}s duration")
                else:
                    # Too short - discard recording
                    if self.is_recording:
                        self.record_process.terminate()
                        self.record_process.wait()
                        if os.path.exists(self.current_recording_path):
                            os.remove(self.current_recording_path)
                        self.is_recording = False
                    print(f"Event too short ({event_duration:.1f}s) - discarded")
                
                self.current_event_start = None
                self.last_loud_time = None
    
    def monitor_stream(self):
        """Monitor the audio stream for loud events"""
        print(f"Monitoring stream: {self.stream_url}")
        print(f"Threshold: {self.threshold_db}dB")
        print(f"Volume boost: {self.volume_boost}x")
        print(f"AGC enabled: {self.use_agc}")
        print(f"Output directory: {self.output_dir}")
        
        # Create ffmpeg process to read audio stream with volume boost
        cmd = [
            'ffmpeg',
            '-i', self.stream_url,
            '-vn',  # No video
            '-acodec', 'pcm_s16le',
            '-ar', str(self.sample_rate),
            '-ac', '1',  # Mono
        ]
        
        # Add volume boost filter if needed
        if self.volume_boost != 1.0:
            cmd.extend(['-af', f'volume={self.volume_boost}'])
        
        cmd.extend(['-f', 's16le', 'pipe:1'])  # Raw 16-bit output
        
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL
        )
        
        bytes_per_chunk = self.chunk_size * 2  # 2 bytes per 16-bit sample
        
        try:
            while self.running:
                # Read audio chunk
                audio_data = process.stdout.read(bytes_per_chunk)
                
                if len(audio_data) < bytes_per_chunk:
                    print("Stream ended or error occurred")
                    break
                
                self.process_audio_chunk(audio_data)
                
        except KeyboardInterrupt:
            pass
        finally:
            process.terminate()
            process.wait()
            
            # Clean up any ongoing recording
            if self.is_recording:
                self.stop_recording(datetime.now())
    
    def start(self):
        """Start monitoring the stream"""
        self.running = True
        self.monitor_thread = threading.Thread(target=self.monitor_stream)
        self.monitor_thread.start()
        
        print("Audio event recorder started. Press Ctrl+C to stop.")
        
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopping recorder...")
            self.stop()
    
    def stop(self):
        """Stop monitoring"""
        self.running = False
        
        if self.monitor_thread:
            self.monitor_thread.join()
        
        if self.is_recording:
            self.stop_recording(datetime.now())
        
        print("Recorder stopped.")
    
    def list_events(self):
        """List all recorded events"""
        if not self.events:
            print("No events recorded yet.")
            return
        
        print(f"\nRecorded Events ({len(self.events)} total):")
        print("-" * 60)
        
        for i, event in enumerate(self.events, 1):
            timestamp = datetime.fromisoformat(event['timestamp'])
            print(f"{i:3d}. {timestamp.strftime('%Y-%m-%d %H:%M:%S')} "
                  f"({event['duration']:.1f}s) -> {event['file']}")

def signal_handler(signum, frame):
    """Handle Ctrl+C gracefully"""
    print("\nReceived interrupt signal. Stopping...")
    sys.exit(0)

def main():
    parser = argparse.ArgumentParser(description='Record loud audio events from go2rtc stream')
    parser.add_argument('stream_url', help='go2rtc stream URL (e.g., http://localhost:1984/api/stream.flv?src=camera_name)')
    parser.add_argument('--threshold', '-t', type=float, default=-30, 
                      help='Volume threshold in dB (default: -30)')
    parser.add_argument('--min-duration', '-d', type=float, default=0.5,
                      help='Minimum event duration in seconds (default: 0.5)')
    parser.add_argument('--max-gap', '-g', type=float, default=5.0,
                      help='Maximum gap between events to group them (default: 5.0)')
    parser.add_argument('--padding', '-p', type=float, default=2.0,
                      help='Recording padding in seconds (default: 2.0)')
    parser.add_argument('--output-dir', '-o', default='recordings',
                      help='Output directory (default: recordings)')
    parser.add_argument('--volume-boost', '-v', type=float, default=1.0,
                      help='Volume boost multiplier (e.g., 2.0 = double volume, default: 1.0)')
    parser.add_argument('--agc', '-a', action='store_true',
                      help='Enable automatic gain control to normalize audio levels')
    parser.add_argument('--list-events', '-l', action='store_true',
                      help='List recorded events and exit')
    
    args = parser.parse_args()
    
    # Setup signal handler
    signal.signal(signal.SIGINT, signal_handler)
    
    # Create recorder instance
    recorder = AudioEventRecorder(
        stream_url=args.stream_url,
        threshold_db=args.threshold,
        min_duration=args.min_duration,
        max_gap=args.max_gap,
        record_padding=args.padding,
        output_dir=args.output_dir,
        volume_boost=args.volume_boost,
        use_agc=args.agc
    )
    
    if args.list_events:
        recorder.list_events()
        return
    
    # Start monitoring
    recorder.start()

if __name__ == "__main__":
    main()