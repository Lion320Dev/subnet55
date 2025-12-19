#!/usr/bin/env python3
"""
Clean cache script that deletes files older than 30 minutes
from top/pre/data_cache directory, running every 30 minutes.
"""

import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path


def parse_timestamp_from_filename(filename):
    """
    Parse timestamp from filename.
    Expected format: cm_data_2025-11-27T10:00:00.000000Z.pkl
    Returns datetime object or None if parsing fails.
    """
    # Extract timestamp pattern: YYYY-MM-DDTHH:MM:SS.ffffffZ
    pattern = r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z)'
    match = re.search(pattern, filename)
    
    if match:
        timestamp_str = match.group(1)
        try:
            # Parse ISO format timestamp
            return datetime.strptime(timestamp_str, '%Y-%m-%dT%H:%M:%S.%fZ')
        except ValueError:
            # Try without microseconds if needed
            try:
                return datetime.strptime(timestamp_str, '%Y-%m-%dT%H:%M:%SZ')
            except ValueError:
                return None
    return None


def clean_old_cache_files(cache_dir, max_age_minutes=30):
    """
    Delete files older than max_age_minutes from cache directory.
    
    Args:
        cache_dir: Path to the cache directory
        max_age_minutes: Maximum age in minutes (default: 30)
    """
    cache_path = Path(cache_dir)
    
    if not cache_path.exists():
        print(f"Cache directory does not exist: {cache_dir}")
        return
    
    if not cache_path.is_dir():
        print(f"Path is not a directory: {cache_dir}")
        return
    
    current_time = datetime.utcnow()
    cutoff_time = current_time - timedelta(minutes=max_age_minutes)
    
    deleted_count = 0
    error_count = 0
    
    print(f"[{current_time.strftime('%Y-%m-%d %H:%M:%S')}] Starting cache cleanup...")
    print(f"Cutoff time: {cutoff_time.strftime('%Y-%m-%d %H:%M:%S')} (files older than {max_age_minutes} minutes)")
    
    for file_path in cache_path.iterdir():
        if file_path.is_file():
            file_timestamp = parse_timestamp_from_filename(file_path.name)
            
            if file_timestamp is None:
                # Skip files that don't match the expected pattern
                continue
            
            if file_timestamp < cutoff_time:
                try:
                    file_path.unlink()
                    deleted_count += 1
                    print(f"Deleted: {file_path.name} (age: {current_time - file_timestamp})")
                except Exception as e:
                    error_count += 1
                    print(f"Error deleting {file_path.name}: {e}")
    
    print(f"Cleanup complete. Deleted: {deleted_count}, Errors: {error_count}")


def main():
    """Main function that runs cleanup every 30 minutes."""
    cache_directory = "/root/sn55/precog/data_cache"
    
    print("Cache cleanup service started.")
    print(f"Monitoring directory: {cache_directory}")
    print("Running cleanup every 30 minutes...")
    print("-" * 60)
    
    # Run initial cleanup
    clean_old_cache_files(cache_directory, max_age_minutes=30)
    
    # Run cleanup every 30 minutes
    while True:
        try:
            time.sleep(30 * 60)  # Sleep for 30 minutes
            clean_old_cache_files(cache_directory, max_age_minutes=30)
        except KeyboardInterrupt:
            print("\nShutting down cache cleanup service...")
            break
        except Exception as e:
            print(f"Unexpected error: {e}")
            # Continue running even if there's an error
            time.sleep(60)  # Wait 1 minute before retrying


if __name__ == "__main__":
    main()

