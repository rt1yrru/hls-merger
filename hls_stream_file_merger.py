
import os
import subprocess
import re
from collections import defaultdict
from pathlib import Path
import sys
import hashlib
import shutil

def compare_files_byte_by_byte(file1, file2):
    """Compare two files byte by byte to check if they're duplicates."""
    try:
        # Get file sizes first for quick check
        size1 = os.path.getsize(file1)
        size2 = os.path.getsize(file2)
        
        if size1 != size2:
            return False
        
        # Use hash comparison for faster duplicate detection
        hash1 = get_file_hash(file1)
        hash2 = get_file_hash(file2)
        
        return hash1 == hash2
                    
    except Exception as e:
        print(f"Error comparing files {file1} and {file2}: {e}")
        return False

def get_file_hash(filepath, chunk_size=8192):
    """Calculate SHA256 hash of a file."""
    sha256_hash = hashlib.sha256()
    try:
        with open(filepath, 'rb') as f:
            for chunk in iter(lambda: f.read(chunk_size), b''):
                sha256_hash.update(chunk)
        return sha256_hash.hexdigest()
    except Exception as e:
        print(f"Error hashing file {filepath}: {e}")
        return None

def extract_resolution(filename):
    """Extract resolution from filename (e.g., '480p', '720p', '360p')."""
    match = re.search(r'(\d+p)', filename, re.IGNORECASE)
    return match.group(1).lower() if match else None

def get_stream_number(filename):
    """Extract stream sequence number from filename."""
    match = re.search(r'_(\d+)(?:\(\d+\))?\.m4s', filename)
    return int(match.group(1)) if match else None

def check_sequence_continuity(stream_files):
    """
    Check if stream files form a continuous sequence.
    Returns: (is_continuous, missing_sequences, sequence_info)
    """
    if not stream_files:
        return False, [], {}
    
    # Extract sequence numbers
    sequences = []
    for file in stream_files:
        seq_num = get_stream_number(file)
        if seq_num is not None:
            sequences.append(seq_num)
    
    if not sequences:
        return False, [], {}
    
    sequences.sort()
    
    min_seq = sequences[0]
    max_seq = sequences[-1]
    expected_count = max_seq - min_seq + 1
    actual_count = len(sequences)
    
    # Find missing sequences
    expected_sequences = set(range(min_seq, max_seq + 1))
    actual_sequences = set(sequences)
    missing = sorted(expected_sequences - actual_sequences)
    
    sequence_info = {
        'min': min_seq,
        'max': max_seq,
        'count': actual_count,
        'expected_count': expected_count,
        'sequences': sequences
    }
    
    is_continuous = (len(missing) == 0)
    
    return is_continuous, missing, sequence_info

def validate_stream_sequences(streams_data):
    """
    Validate all streams have continuous sequences.
    Returns dict with validation results for each resolution.
    """
    validation_results = {}
    
    for resolution, data in streams_data.items():
        if data.get('error'):
            validation_results[resolution] = {
                'valid': False,
                'reason': 'Duplicate file mismatch'
            }
            continue
        
        if not data.get('streams'):
            validation_results[resolution] = {
                'valid': False,
                'reason': 'No stream files found'
            }
            continue
        
        is_continuous, missing, seq_info = check_sequence_continuity(data['streams'])
        
        validation_results[resolution] = {
            'valid': is_continuous,
            'missing': missing,
            'sequence_info': seq_info,
            'reason': None if is_continuous else 'Missing sequences'
        }
    
    return validation_results

def print_sequence_report(resolution, validation_result):
    """Print detailed sequence validation report."""
    print(f"\n  Sequence Analysis for {resolution}:")
    
    if not validation_result['valid']:
        print(f"    ✗ Status: INVALID - {validation_result.get('reason', 'Unknown error')}")
        
        if 'missing' in validation_result and validation_result['missing']:
            seq_info = validation_result['sequence_info']
            print(f"    Range: {seq_info['min']} to {seq_info['max']}")
            print(f"    Found: {seq_info['count']} files")
            print(f"    Expected: {seq_info['expected_count']} files")
            print(f"    Missing sequences: {validation_result['missing']}")
            
            # Show detailed missing list if not too many
            if len(validation_result['missing']) <= 20:
                print(f"    Missing files:")
                for seq in validation_result['missing']:
                    print(f"      - Sequence {seq}")
            else:
                print(f"    (Total {len(validation_result['missing'])} missing sequences)")
    else:
        seq_info = validation_result['sequence_info']
        print(f"    ✓ Status: VALID")
        print(f"    Range: {seq_info['min']} to {seq_info['max']}")
        print(f"    Files: {seq_info['count']} (complete sequence)")

def check_ffmpeg_available():
    """Check if ffmpeg is available in system PATH."""
    try:
        subprocess.run(['ffmpeg', '-version'], 
                      capture_output=True, 
                      check=True)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False

def find_streams_in_directory(directory):
    """
    Analyze directory and group files by resolution streams.
    Returns a dict: {resolution: {'init': init_file, 'streams': [stream_files]}}
    """
    streams = defaultdict(lambda: {'init': None, 'streams': []})
    
    try:
        files = os.listdir(directory)
    except Exception as e:
        print(f"Error reading directory {directory}: {e}")
        return {}
    
    # First pass: find init files
    for file in files:
        if file.startswith('init_') and file.endswith('.mp4'):
            resolution = extract_resolution(file)
            if resolution:
                if streams[resolution]['init']:
                    print(f"Warning: Multiple init files found for {resolution} in {directory}")
                streams[resolution]['init'] = file
    
    # Second pass: find stream files
    stream_files = defaultdict(list)
    for file in files:
        if file.endswith('.m4s'):
            resolution = extract_resolution(file)
            if resolution:
                stream_files[resolution].append(file)
    
    # Handle duplicates and sort streams
    for resolution, files_list in stream_files.items():
        # Group by base name (without (1), (2) etc.)
        file_groups = defaultdict(list)
        for file in files_list:
            # Remove (1), (2), etc. and get base name
            base_name = re.sub(r'\(\d+\)', '', file)
            file_groups[base_name].append(file)
        
        # Check for duplicates
        final_streams = []
        skip_concat = False
        
        for base_name, duplicates in sorted(file_groups.items(), key=lambda x: get_stream_number(x[0]) or 0):
            if len(duplicates) > 1:
                # Multiple files with same base name found
                print(f"  Warning: Found {len(duplicates)} duplicate(s) for {base_name}")
                
                # Find the file without parentheses (original)
                main_file = next((f for f in duplicates if '(' not in f), duplicates[0])
                
                all_identical = True
                for dup_file in duplicates:
                    if dup_file != main_file:
                        full_path_main = os.path.join(directory, main_file)
                        full_path_dup = os.path.join(directory, dup_file)
                        
                        print(f"  Comparing: {main_file} vs {dup_file}...", end=' ')
                        
                        if not compare_files_byte_by_byte(full_path_main, full_path_dup):
                            all_identical = False
                            print("NOT IDENTICAL!")
                            print(f"  ✗ ERROR: Files are different!")
                            print(f"  ✗ Skipping concatenation for {resolution} stream in {directory}")
                            skip_concat = True
                            break
                        else:
                            print("Identical ✓")
                
                if skip_concat:
                    break
                
                print(f"  Using: {main_file}")
                final_streams.append(main_file)
            else:
                final_streams.append(duplicates[0])
        
        if skip_concat:
            streams[resolution]['error'] = True
        else:
            # Sort streams by sequence number
            final_streams.sort(key=lambda x: get_stream_number(x) or 0)
            streams[resolution]['streams'] = final_streams
    
    return dict(streams)

def concatenate_stream(directory, resolution, init_file, stream_files, output_dir, force=False):
    """Concatenate init and stream files for a specific resolution."""
    dir_name = os.path.basename(directory.rstrip('/\\'))
    merge_output = os.path.join(output_dir, f"{dir_name}_merge_{resolution}.mp4")
    final_output = os.path.join(output_dir, f"{dir_name}_{resolution}.mp4")
    
    # Check if final output already exists
    if os.path.exists(final_output):
        if not force:
            print(f"  ⚠ Output file already exists: {final_output}")
            response = input(f"  Overwrite? (y/n): ").strip().lower()
            if response != 'y':
                print(f"  Skipped {resolution} stream")
                return None
    
    # Build file list for concatenation
    files_to_concat = [os.path.join(directory, init_file)]
    files_to_concat.extend([os.path.join(directory, stream) for stream in stream_files])
    
    print(f"\n  Processing {resolution} stream:")
    print(f"  - Init file: {init_file}")
    print(f"  - Stream files: {len(stream_files)}")
    print(f"  - Total files: {len(files_to_concat)}")
    
    # Verify all files exist
    for file in files_to_concat:
        if not os.path.exists(file):
            print(f"  ✗ Error: File not found: {file}")
            return False
    
    # Concatenate using binary mode
    try:
        print(f"  Concatenating files...", end=' ')
        with open(merge_output, 'wb') as outfile:
            for i, file in enumerate(files_to_concat):
                with open(file, 'rb') as infile:
                    shutil.copyfileobj(infile, outfile, length=1024*1024)
        
        print(f"✓")
        print(f"  ✓ Created: {merge_output}")
        
        # Verify file size
        expected_size = sum(os.path.getsize(f) for f in files_to_concat)
        actual_size = os.path.getsize(merge_output)
        if expected_size != actual_size:
            print(f"  ⚠ Warning: Size mismatch (expected: {expected_size}, got: {actual_size})")
        
    except Exception as e:
        print(f"✗")
        print(f"  ✗ Error during concatenation: {e}")
        # Clean up partial file
        if os.path.exists(merge_output):
            try:
                os.remove(merge_output)
            except:
                pass
        return False
    
    # Fix with ffmpeg
    try:
        print(f"  Running FFmpeg...", end=' ')
        
        ffmpeg_command = [
            'ffmpeg',
            '-i', merge_output,
            '-c', 'copy',
            '-movflags', '+faststart',
            '-y',  # Overwrite output file if exists
            '-loglevel', 'error',
            final_output
        ]
        
        result = subprocess.run(
            ffmpeg_command,
            capture_output=True,
            text=True,
            check=True
        )
        
        print(f"✓")
        print(f"  ✓ Created: {final_output}")
        
        # Verify output file exists and has content
        if os.path.exists(final_output) and os.path.getsize(final_output) > 0:
            size_mb = os.path.getsize(final_output) / (1024 * 1024)
            print(f"  ✓ File size: {size_mb:.2f} MB")
            
            # Remove merge file after successful processing
            try:
                os.remove(merge_output)
                print(f"  ✓ Cleaned up temporary file")
            except Exception as e:
                print(f"  ⚠ Warning: Could not remove temp file: {e}")
            
            return True
        else:
            print(f"  ✗ Output file is empty or missing")
            return False
        
    except subprocess.CalledProcessError as e:
        print(f"✗")
        print(f"  ✗ FFmpeg error:")
        if e.stderr:
            print(f"     {e.stderr}")
        return False
    except Exception as e:
        print(f"✗")
        print(f"  ✗ Unexpected error during FFmpeg processing: {e}")
        return False

def process_directory(directory, output_dir, skip_sequence_check=False, force_process_incomplete=False):
    """Process a single directory and create output files for each resolution stream."""
    print(f"\n{'='*70}")
    print(f"Processing: {os.path.basename(directory)}")
    print(f"{'='*70}")
    
    streams = find_streams_in_directory(directory)
    
    if not streams:
        print(f"  ⚠ No valid streams found")
        return {'success': 0, 'failed': 0, 'skipped': 0}
    
    print(f"  Found {len(streams)} resolution stream(s): {', '.join(streams.keys())}")
    
    # Validate sequences
    if not skip_sequence_check:
        print(f"\n  {'─'*66}")
        print(f"  Validating Sequences...")
        print(f"  {'─'*66}")
        
        validation_results = validate_stream_sequences(streams)
        
        # Print detailed reports
        has_invalid = False
        for resolution in sorted(validation_results.keys()):
            result = validation_results[resolution]
            print_sequence_report(resolution, result)
            if not result['valid']:
                has_invalid = True
        
        # If there are invalid sequences, ask user what to do
        if has_invalid and not force_process_incomplete:
            print(f"\n  {'─'*66}")
            print(f"  ⚠ WARNING: Some streams have missing sequences!")
            print(f"  {'─'*66}")
            print(f"\n  Options:")
            print(f"    1. Skip this directory")
            print(f"    2. Process only complete sequences")
            print(f"    3. Process all (including incomplete)")
            
            while True:
                choice = input(f"\n  Your choice (1/2/3): ").strip()
                if choice in ['1', '2', '3']:
                    break
                print(f"  Invalid choice. Please enter 1, 2, or 3.")
            
            if choice == '1':
                print(f"  Skipping directory.")
                return {'success': 0, 'failed': 0, 'skipped': len(streams)}
            elif choice == '2':
                # Filter out invalid streams
                streams = {k: v for k, v in streams.items() 
                          if validation_results[k]['valid']}
                if not streams:
                    print(f"  No valid streams to process.")
                    return {'success': 0, 'failed': 0, 'skipped': len(validation_results)}
            # choice == '3' continues with all streams
    
    success_count = 0
    fail_count = 0
    skip_count = 0
    
    for resolution in sorted(streams.keys()):
        data = streams[resolution]
        
        if data.get('error'):
            print(f"\n  ✗ Skipping {resolution} stream due to duplicate file mismatch")
            fail_count += 1
            continue
            
        if not data['init']:
            print(f"\n  ✗ No init file found for {resolution} stream")
            fail_count += 1
            continue
            
        if not data['streams']:
            print(f"\n  ✗ No stream files found for {resolution} stream")
            fail_count += 1
            continue
        
        result = concatenate_stream(directory, resolution, data['init'], 
                                    data['streams'], output_dir)
        
        if result is True:
            success_count += 1
        elif result is False:
            fail_count += 1
        else:  # None = skipped
            skip_count += 1
    
    return {'success': success_count, 'failed': fail_count, 'skipped': skip_count}

def main():
    """Main function to process all subdirectories."""
    print(f"\n{'#'*70}")
    print(f"# {'STREAM MERGER TOOL':^66} #")
    print(f"{'#'*70}\n")
    
    # Check for ffmpeg
    print("Checking for FFmpeg...", end=' ')
    if not check_ffmpeg_available():
        print("✗")
        print("\n✗ ERROR: FFmpeg not found in system PATH!")
        print("  Please install FFmpeg and ensure it's in your PATH.")
        print("  Download from: https://ffmpeg.org/download.html")
        sys.exit(1)
    print("✓")
    
    # Get current working directory
    root_dir = os.getcwd()
    output_dir = root_dir
    
    print(f"Root directory: {root_dir}")
    print(f"Output directory: {output_dir}")
    
    # Get all subdirectories
    try:
        items = os.listdir(root_dir)
        directories = [
            os.path.join(root_dir, item) 
            for item in items 
            if os.path.isdir(os.path.join(root_dir, item)) and not item.startswith('.')
        ]
    except Exception as e:
        print(f"\n✗ Error listing directories: {e}")
        sys.exit(1)
    
    if not directories:
        print("\n⚠ No subdirectories found!")
        sys.exit(0)
    
    print(f"\nFound {len(directories)} subdirectories to process")
    
    # Ask for confirmation
    print(f"\nDirectories to process:")
    for i, d in enumerate(directories, 1):
        print(f"  {i}. {os.path.basename(d)}")
    
    # Ask about sequence checking
    print(f"\nSequence Validation:")
    print(f"  Do you want to check for missing sequence files?")
    check_sequences = input(f"  (y/n, default=y): ").strip().lower()
    skip_sequence_check = (check_sequences == 'n')
    
    response = input(f"\nProceed with processing? (y/n): ").strip().lower()
    if response != 'y':
        print("Operation cancelled.")
        sys.exit(0)
    
    # Process each directory
    total_stats = {'success': 0, 'failed': 0, 'skipped': 0}
    
    for i, directory in enumerate(directories, 1):
        print(f"\n[{i}/{len(directories)}]")
        try:
            stats = process_directory(directory, output_dir, 
                                     skip_sequence_check=skip_sequence_check)
            total_stats['success'] += stats['success']
            total_stats['failed'] += stats['failed']
            total_stats['skipped'] += stats['skipped']
        except Exception as e:
            print(f"  ✗ Unexpected error: {e}")
            import traceback
            traceback.print_exc()
            total_stats['failed'] += 1
            continue
    
    # Final summary
    print(f"\n{'#'*70}")
    print(f"# {'PROCESSING COMPLETE':^66} #")
    print(f"{'#'*70}")
    print(f"\nTotal Summary:")
    print(f"  ✓ Successful: {total_stats['success']}")
    print(f"  ✗ Failed: {total_stats['failed']}")
    print(f"  ⊘ Skipped: {total_stats['skipped']}")
    print(f"  Total processed: {total_stats['success'] + total_stats['failed'] + total_stats['skipped']}")
    print(f"\nOutput files are in: {output_dir}")
    print()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n✗ Operation cancelled by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
