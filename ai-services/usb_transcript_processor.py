"""
AWS Lambda function to process SageMaker async endpoint output.
Triggered by SNS notification when SageMaker async inference completes.
Parses the transcription result and saves it to S3.
"""

import json
import os
import boto3
from datetime import datetime
from urllib.parse import urlparse

# Initialize AWS clients
s3_client = boto3.client('s3')

# Configuration
OUTPUT_BUCKET = os.environ.get('OUTPUT_BUCKET')
RESULTS_PREFIX = os.environ.get('RESULTS_PREFIX', 'results')

def parse_s3_uri(s3_uri):
    """Parse S3 URI into bucket and key components."""
    if not s3_uri.startswith('s3://'):
        raise ValueError(f"Invalid S3 URI: {s3_uri}")
    
    s3_parts = s3_uri.replace('s3://', '').split('/', 1)
    bucket = s3_parts[0]
    key = s3_parts[1] if len(s3_parts) > 1 else ''
    
    return bucket, key

def parse_speaker_transcript(result_data):
    """
    Parse the transcription result to extract speaker segments and format as "speaker: text"
    """
    parsed_transcript = []
    
    try:
        # Handle the case where result is a list containing a JSON string
        if isinstance(result_data, list) and len(result_data) > 0:
            # The first element should be a JSON string, parse it
            inner_result = json.loads(result_data[0])
        else:
            # Direct dictionary response
            inner_result = result_data
        
        # Extract segments from the parsed data
        segments = inner_result.get("segments", [])
        
        # Group consecutive segments by the same speaker
        current_speaker = None
        current_text_parts = []
        
        for segment in segments:
            speaker = segment.get("speaker", "UNKNOWN")
            text = segment.get("text", "").strip()
            
            if current_speaker == speaker:
                # Same speaker, add to current text
                current_text_parts.append(text)
            else:
                # Different speaker, save previous speaker's text if any
                if current_speaker is not None and current_text_parts:
                    combined_text = " ".join(current_text_parts).strip()
                    parsed_transcript.append(f"**{current_speaker}**: {combined_text}")
                
                # Start new speaker segment
                current_speaker = speaker
                current_text_parts = [text]
        
        # Don't forget the last speaker segment
        if current_speaker is not None and current_text_parts:
            combined_text = " ".join(current_text_parts).strip()
            parsed_transcript.append(f"**{current_speaker}**: {combined_text}")
        
        # Use double line breaks for proper markdown paragraph separation
        return "\n\n".join(parsed_transcript)
    
    except Exception as e:
        print(f"Error parsing speaker transcript: {e}")
        # Fallback to original text extraction
        if isinstance(result_data, list) and len(result_data) > 0:
            try:
                inner_result = json.loads(result_data[0])
                return inner_result.get("text", "")
            except:
                return str(result_data[0])
        else:
            return result_data.get("text", "")

def clean_sagemaker_result(raw_result):
    """Clean and properly format the raw SageMaker result."""
    try:
        # Handle list format where first element is JSON string
        if isinstance(raw_result, list) and len(raw_result) > 0:
            # Filter out non-string elements (like "application/json")
            json_strings = [item for item in raw_result if isinstance(item, str) and item.strip().startswith('{')]
            
            if json_strings:
                # Parse the JSON string
                parsed_result = json.loads(json_strings[0])
                return parsed_result
            else:
                # Fallback to original format
                return raw_result
        else:
            # Direct dictionary response
            return raw_result
            
    except Exception as e:
        print(f"Error cleaning SageMaker result: {e}")
        return raw_result

def read_sagemaker_output(s3_uri):
    """Read and parse SageMaker output from S3."""
    print(f"Reading SageMaker output from: {s3_uri}")
    
    try:
        bucket, key = parse_s3_uri(s3_uri)
        
        # Get the object from S3
        response = s3_client.get_object(Bucket=bucket, Key=key)
        content = response['Body'].read().decode('utf-8')
        
        # Parse JSON content
        raw_result = json.loads(content)
        print(f"Initial parsed result: {json.dumps(raw_result, indent=2)}")
        
        # Clean the raw result
        cleaned_result = clean_sagemaker_result(raw_result)
        print(f"Cleaned result preview: {json.dumps(cleaned_result, indent=2)[:500]}...")
        
        # Parse the result to extract speaker-formatted transcript
        speaker_transcript = parse_speaker_transcript(raw_result)
        
        print(f"Final speaker transcript preview: {speaker_transcript[:200]}...")
        
        return speaker_transcript, cleaned_result
        
    except Exception as e:
        print(f"Error reading SageMaker output: {str(e)}")
        raise

def extract_file_identifier(s3_input_path):
    """Extract file identifier from input S3 path."""
    try:
        # Get filename from S3 path
        filename = s3_input_path.split('/')[-1]
        # Remove extension
        file_identifier = os.path.splitext(filename)[0]
        return file_identifier
    except Exception:
        # Fallback to timestamp if extraction fails
        return f"transcript_{int(datetime.now().timestamp())}"

def save_transcript_to_s3(transcript, file_identifier, metadata=None):
    """Save transcript and metadata to S3."""
    try:
        # Create transcript content
        transcript_content = {
            'transcript': transcript,
            'file_identifier': file_identifier,
            'timestamp': datetime.now().isoformat(),
            'metadata': metadata or {}
        }
        
        # Save as JSON
        json_key = f'{RESULTS_PREFIX}/{file_identifier}/transcript.json'
        json_content = json.dumps(transcript_content, indent=2, ensure_ascii=False)
        
        s3_client.put_object(
            Bucket=OUTPUT_BUCKET,
            Key=json_key,
            Body=json_content.encode('utf-8'),
            ContentType='application/json'
        )
        
        # Also save as plain text for convenience
        txt_key = f'{RESULTS_PREFIX}/{file_identifier}/transcript.txt'
        s3_client.put_object(
            Bucket=OUTPUT_BUCKET,
            Key=txt_key,
            Body=transcript.encode('utf-8'),
            ContentType='text/plain'
        )
        
        print(f"Transcript saved to:")
        print(f"  JSON: s3://{OUTPUT_BUCKET}/{json_key}")
        print(f"  Text: s3://{OUTPUT_BUCKET}/{txt_key}")
        
        return {
            'json_uri': f's3://{OUTPUT_BUCKET}/{json_key}',
            'text_uri': f's3://{OUTPUT_BUCKET}/{txt_key}'
        }
        
    except Exception as e:
        print(f"Error saving transcript to S3: {str(e)}")
        raise

def parse_sns_message(event):
    """Parse SNS message to extract SageMaker output information."""
    try:
        # Handle different event formats
        if 'Records' in event:
            # SNS trigger format
            record = event['Records'][0]
            if record.get('EventSource') == 'aws:sns':
                message = json.loads(record['Sns']['Message'])
            else:
                message = record
        else:
            # Direct invocation format
            message = event
        
        print(f"Parsed SNS message: {json.dumps(message, indent=2)}")
        
        # Extract output location from message
        output_location = None
        input_location = None
        
        # Try different message formats
        if 'outputLocation' in message:
            output_location = message['outputLocation']
        elif 'OutputLocation' in message:
            output_location = message['OutputLocation']
        elif 'responseParameters' in message:
            output_location = message['responseParameters'].get('outputLocation')
        
        if 'inputLocation' in message:
            input_location = message['inputLocation']
        elif 'InputLocation' in message:
            input_location = message['InputLocation']
        elif 'requestParameters' in message:
            input_location = message['requestParameters'].get('inputLocation')
        
        return {
            'output_location': output_location,
            'input_location': input_location,
            'full_message': message
        }
        
    except Exception as e:
        print(f"Error parsing SNS message: {str(e)}")
        raise

def lambda_handler(event, context):
    """Main Lambda handler function."""
    print(f"Received event: {json.dumps(event, indent=2)}")
    
    try:
        # Parse SNS message
        message_data = parse_sns_message(event)
        output_location = message_data['output_location']
        input_location = message_data['input_location']
        
        if not output_location:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'No output location found in SNS message'
                })
            }
        
        print(f"Processing SageMaker output: {output_location}")
        print(f"Original input: {input_location}")
        
        # Read and parse SageMaker output
        speaker_transcript, raw_result = read_sagemaker_output(output_location)
        
        if not speaker_transcript:
            print("Warning: Empty transcript received")
            speaker_transcript = "[No transcription available]"
        
        # Extract file identifier
        file_identifier = extract_file_identifier(input_location) if input_location else "unknown"
        
        # Prepare metadata
        metadata = {
            'sagemaker_output_location': output_location,
            'sagemaker_input_location': input_location,
            'raw_sagemaker_result': raw_result,
            'processing_timestamp': datetime.now().isoformat()
        }
        
        # Save transcript to S3
        s3_locations = save_transcript_to_s3(speaker_transcript, file_identifier, metadata)
        
        print(f"Transcript processing completed for: {file_identifier}")
        print(f"Transcript preview: {speaker_transcript[:200]}...")
        
        return {
            'statusCode': 200,
            'body': json.dumps({
                'message': 'Transcript processed successfully',
                'file_identifier': file_identifier,
                'transcript_preview': speaker_transcript[:200] + ('...' if len(speaker_transcript) > 200 else ''),
                'transcript_length': len(speaker_transcript),
                's3_locations': s3_locations,
                'sagemaker_output_location': output_location
            })
        }
        
    except Exception as e:
        print(f"Error processing SageMaker output: {str(e)}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'details': str(e)
            })
        }
