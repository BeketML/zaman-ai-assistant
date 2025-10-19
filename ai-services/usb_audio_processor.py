"""
AWS Lambda function to process audio/video files from S3.
Triggered by API Gateway with JSON body containing file_location.
Extracts audio if necessary and sends to SageMaker async endpoint.
"""

import json
import os
import tempfile
import boto3
import subprocess
import re
import unicodedata
from datetime import datetime

def sanitize_filename(filename):
    """
    Sanitize filename to be ASCII-safe for S3 keys.
    Removes or transliterates non-ASCII characters to prevent AWS signature errors.
    """
    # Normalize unicode characters
    filename = unicodedata.normalize('NFKD', filename)
    
    # Remove or replace non-ASCII characters
    filename = filename.encode('ascii', 'ignore').decode('ascii')
    
    # Replace spaces and special characters with underscores
    filename = re.sub(r'[^\w\-_.]', '_', filename)
    
    # Remove multiple consecutive underscores
    filename = re.sub(r'_+', '_', filename)
    
    # Remove leading/trailing underscores
    filename = filename.strip('_')
    
    # Ensure we have something left
    if not filename:
        filename = 'audio_file'
    
    return filename

def generate_safe_s3_key(original_key):
    """
    Generate a new S3 key that is ASCII-safe using timestamp and sanitized filename.
    """
    # Extract the original filename
    original_filename = os.path.basename(original_key)
    
    # Split name and extension
    name, ext = os.path.splitext(original_filename)
    
    # Sanitize the filename
    safe_name = sanitize_filename(name)
    
    # Add timestamp
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    
    # Create new filename with timestamp
    new_filename = f"{timestamp}_{safe_name}.wav"
      # Return new key (keeping any directory structure from original)
    directory = os.path.dirname(original_key)
    if directory:
        return f"{directory}/processed/{new_filename}"
    else:
        return f"processed/{new_filename}"

# Initialize AWS clients
s3_client = boto3.client('s3')
sagemaker_client = boto3.client('sagemaker-runtime')

# Configuration
INPUT_BUCKET = os.environ.get('INPUT_BUCKET')
OUTPUT_BUCKET = os.environ.get('OUTPUT_BUCKET')
SAGEMAKER_ENDPOINT = os.environ.get('SAGEMAKER_ENDPOINT')

def download_from_s3(s3_uri):
    """Download file from S3 URI to temporary file."""
    print(f"Downloading from S3: {s3_uri}")
    
    # Parse S3 URI
    s3_parts = s3_uri.replace('s3://', '').split('/', 1)
    bucket = s3_parts[0]
    key = s3_parts[1]
    
    # Create temporary file
    temp_file = tempfile.NamedTemporaryFile(delete=False)
    temp_file.close()
    
    try:
        s3_client.download_file(bucket, key, temp_file.name)
        return temp_file.name
    except Exception as e:
        print(f"Error downloading from S3: {str(e)}")
        os.unlink(temp_file.name)
        raise

def convert_to_wav(input_path, output_path):
    """Convert audio/video file to WAV format using ffmpeg."""
    print(f"Converting to WAV: {input_path} -> {output_path}")
    
    # First, let's check if the input file exists and has content
    if not os.path.exists(input_path):
        raise Exception(f"Input file does not exist: {input_path}")
    
    file_size = os.path.getsize(input_path)
    if file_size < 1024:  # Less than 1KB
        raise Exception(f"Input file too small ({file_size} bytes), likely corrupted")
    
    print(f"Input file size: {file_size} bytes")
    
    try:
        # First try with input validation
        command = [
            'ffmpeg',
            '-y',  # Force overwrite
            '-f', 'mp4',  # Force input format
            '-i', input_path,
            '-vn',  # No video
            '-acodec', 'pcm_s16le',  # WAV codec
            '-ar', '16000',  # 16kHz sample rate
            '-ac', '1',  # Mono
            output_path
        ]
        
        subprocess.run(command, check=True, capture_output=True)
        return output_path
    except subprocess.CalledProcessError as e:
        print(f"First ffmpeg attempt failed: {e.stderr.decode() if e.stderr else 'No stderr'}")
        
        # Try without forcing input format
        try:
            command = [
                'ffmpeg',
                '-y',  # Force overwrite
                '-i', input_path,
                '-vn',  # No video
                '-acodec', 'pcm_s16le',  # WAV codec
                '-ar', '16000',  # 16kHz sample rate
                '-ac', '1',  # Mono
                output_path
            ]
            
            subprocess.run(command, check=True, capture_output=True)
            return output_path
        except subprocess.CalledProcessError as e2:
            print(f"Second ffmpeg attempt failed: {e2.stderr.decode() if e2.stderr else 'No stderr'}")
            raise Exception(f"ffmpeg conversion failed: {e2.stderr.decode() if e2.stderr else str(e2)}")
    except Exception as e:
        print(f"Error converting to WAV: {str(e)}")
        raise

def convert_audio_simple(input_path, output_path):
    """Alternative audio processing using simpler ffmpeg command."""
    print(f"Converting audio (simple): {input_path} -> {output_path}")
    
    # Check input file
    if not os.path.exists(input_path):
        raise Exception(f"Input file does not exist: {input_path}")
    
    file_size = os.path.getsize(input_path)
    print(f"Input file size: {file_size} bytes")
    
    if file_size < 1024:
        raise Exception(f"Input file too small ({file_size} bytes), likely corrupted")
    
    # Try multiple approaches
    conversion_attempts = [
        # Attempt 1: Basic conversion
        [
            'ffmpeg', '-y', '-i', input_path,
            '-ar', '16000', '-ac', '1', '-f', 'wav', output_path
        ],
        # Attempt 2: With input format detection
        [
            'ffmpeg', '-y', '-analyzeduration', '2147483647', '-probesize', '2147483647',
            '-i', input_path, '-ar', '16000', '-ac', '1', '-f', 'wav', output_path
        ],
        # Attempt 3: Audio only extraction first
        [
            'ffmpeg', '-y', '-i', input_path, '-vn', '-acodec', 'copy', 
            '-f', 'mp4', '/tmp/audio_only.mp4'
        ]
    ]
    
    for i, command in enumerate(conversion_attempts):
        try:
            print(f"Conversion attempt {i+1}: {' '.join(command)}")
            result = subprocess.run(command, capture_output=True, text=True, timeout=300)
            
            if result.returncode == 0:
                # If this was the audio extraction step, do final conversion
                if i == 2:  # Audio extraction successful
                    final_command = [
                        'ffmpeg', '-y', '-i', '/tmp/audio_only.mp4',
                        '-ar', '16000', '-ac', '1', '-f', 'wav', output_path
                    ]
                    result = subprocess.run(final_command, capture_output=True, text=True, timeout=300)
                    if result.returncode == 0:
                        # Clean up intermediate file
                        try:
                            os.unlink('/tmp/audio_only.mp4')
                        except:
                            pass
                        return output_path
                else:
                    return output_path
            else:
                print(f"Attempt {i+1} failed with return code {result.returncode}")
                if result.stderr:
                    print(f"stderr: {result.stderr[:500]}...")  # Truncate long error messages
                
        except subprocess.TimeoutExpired:
            print(f"Attempt {i+1} timed out")
        except Exception as e:
            print(f"Attempt {i+1} exception: {str(e)}")
    
    # If all attempts failed, raise an error
    raise Exception("All conversion attempts failed. The input file may be corrupted or in an unsupported format.")

def upload_to_s3(file_path, bucket, key):
    """Upload file to S3."""
    print(f"Uploading to S3: s3://{bucket}/{key}")
    
    try:
        s3_client.upload_file(file_path, bucket, key)
        return f's3://{bucket}/{key}'
    except Exception as e:
        print(f"Error uploading to S3: {str(e)}")
        raise

def invoke_sagemaker_async(s3_input_path):
    """Send audio file to SageMaker async endpoint."""
    print(f"Invoking SageMaker endpoint with: {s3_input_path}")
    
    try:
        response = sagemaker_client.invoke_endpoint_async(
            EndpointName=SAGEMAKER_ENDPOINT,
            ContentType='audio/x-audio',
            InputLocation=s3_input_path
        )
        
        output_location = response['OutputLocation']
        print(f"SageMaker async inference started. Output: {output_location}")
        return output_location
    except Exception as e:
        print(f"Error invoking SageMaker endpoint: {str(e)}")
        raise

def lambda_handler(event, context):
    """Main Lambda handler function."""
    print(f"Received event: {json.dumps(event, indent=2)}")
    
    # CORS headers to include in all responses
    cors_headers = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Accept, Authorization',
        'Access-Control-Max-Age': '86400'
    }
    
    # Handle OPTIONS request for CORS preflight (REST API format)
    if event.get('httpMethod') == 'OPTIONS' or event.get('requestContext', {}).get('http', {}).get('method') == 'OPTIONS':
        return {
            'statusCode': 200,
            'headers': cors_headers,
            'body': ''
        }
    
    try:
        # Parse request body
        if 'body' in event:
            if isinstance(event['body'], str):
                body = json.loads(event['body'])
            else:
                body = event['body']
        else:
            body = event
        
        print(body)

        file_location = body[0]
        
        if not file_location:
            return {
                'statusCode': 400,
                'headers': cors_headers,
                'body': json.dumps({
                    'error': 'file_location parameter is required',
                    'usage': 'Provide S3 URI like: s3://bucket/path/audio_file.mp3',
                    'supported_formats': ['mp3', 'wav', 'mp4', 'avi', 'm4a', 'aac', 'flac']
                })
            }
        
        temp_files = []
        
        try:
            # Process S3 file only
            source_path = download_from_s3(file_location)
            temp_files.append(source_path)
              # Extract filename for identifier
            s3_key = file_location.split('/')[-1]
            file_identifier = os.path.splitext(s3_key)[0]
            
            # Convert to WAV format
            wav_temp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
            wav_temp.close()
            temp_files.append(wav_temp.name)
            
            try:
                # Try ffmpeg first
                convert_to_wav(source_path, wav_temp.name)
            except:
                # Fallback to simpler ffmpeg command
                print("Standard ffmpeg failed, trying simpler command...")
                convert_audio_simple(source_path, wav_temp.name)
            
            # Generate ASCII-safe S3 key using sanitization
            safe_s3_key = generate_safe_s3_key(s3_key)
            
            # Upload processed audio to S3 with safe key
            s3_uri = upload_to_s3(wav_temp.name, INPUT_BUCKET, safe_s3_key)
            
            # Send to SageMaker async endpoint
            output_location = invoke_sagemaker_async(s3_uri)
            
            # Generate expected transcript output locations
            # Extract file identifier from safe_s3_key (remove timestamp prefix and .wav extension)
            transcript_file_identifier = os.path.splitext(os.path.basename(safe_s3_key))[0]
            
            expected_transcript_json = f's3://{OUTPUT_BUCKET}/results/{transcript_file_identifier}/transcript.json'
            expected_transcript_txt = f's3://{OUTPUT_BUCKET}/results/{transcript_file_identifier}/transcript.txt'
            
            return {
                'statusCode': 200,
                'headers': {
                    **cors_headers,
                    'Content-Type': 'application/json'
                },
                'body': json.dumps({
                    'message': 'Audio processing started successfully',
                    'original_filename': s3_key,
                    'safe_s3_key': safe_s3_key,
                    'input_s3_uri': s3_uri,
                    'sagemaker_output_location': output_location,
                    'expected_transcript_locations': {
                        'json': expected_transcript_json,
                        'text': expected_transcript_txt
                    }
                })
            }
            
        finally:
            # Clean up temporary files
            for temp_file in temp_files:
                try:
                    if os.path.isdir(temp_file):
                        import shutil
                        shutil.rmtree(temp_file)
                    else:
                        os.unlink(temp_file)
                except:
                    pass
    
    except Exception as e:
        print(f"Error processing request: {str(e)}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        
        return {
            'statusCode': 500,
            'headers': cors_headers,
            'body': json.dumps({
                'error': 'Internal server error',
                'details': str(e)
            })
        }