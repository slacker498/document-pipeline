import base64
import json
import os
import datetime
from flask import Flask, request
from google.cloud import storage, bigquery

app = Flask(__name__)

# Initialize GCP clients
# We initialize them lazily to avoid issues during startup if permissions aren't set
storage_client = None
bigquery_client = None

def get_storage_client():
    global storage_client
    if not storage_client:
        storage_client = storage.Client()
    return storage_client

def get_bigquery_client():
    global bigquery_client
    if not bigquery_client:
        bigquery_client = bigquery.Client()
    return bigquery_client

@app.route("/", methods=["POST"])
def process_document():
    """Receive and parse Pub/Sub messages."""
    envelope = request.get_json()
    if not envelope:
        msg = "no Pub/Sub message received"
        print(f"error: {msg}")
        return f"Bad Request: {msg}", 400

    if not isinstance(envelope, dict) or "message" not in envelope:
        msg = "invalid Pub/Sub message format"
        print(f"error: {msg}")
        return f"Bad Request: {msg}", 400

    pubsub_message = envelope["message"]

    if isinstance(pubsub_message, dict) and "data" in pubsub_message:
        try:
            data = base64.b64decode(pubsub_message["data"]).decode("utf-8")
            event_data = json.loads(data)
        except Exception as e:
            msg = f"Failed to decode message data: {e}"
            print(f"error: {msg}")
            return f"Bad Request: {msg}", 400
    else:
        msg = "Message missing data payload"
        print(f"error: {msg}")
        return f"Bad Request: {msg}", 400

    bucket_name = event_data.get("bucket")
    file_name = event_data.get("name")

    if not bucket_name or not file_name:
        msg = "Bucket or file name missing from event data"
        print(f"error: {msg}")
        # Return 204 to ack the message as we can't do anything with it
        return f"No Content: {msg}", 204
    
    print(f"Processing file: gs://{bucket_name}/{file_name}")

    try:
        # 1. Download file from GCS
        storage_cli = get_storage_client()
        bucket = storage_cli.bucket(bucket_name)
        blob = bucket.blob(file_name)
        
        # In a real app we might stream it, but for text/OCR simulation we download
        content_bytes = blob.download_as_bytes()
        
        # 2. Simulate OCR / Metadata Extraction
        # Let's assume it's text for simplicity of the word count simulation
        try:
            text_content = content_bytes.decode('utf-8')
            word_count = len(text_content.split())
        except UnicodeDecodeError:
            # If it's a binary file (e.g., pdf/image), simulate OCR with a random word count
            word_count = len(content_bytes) // 5  # arbitrary simulation
            
        # Simulate tagging based on content
        tags = "document"
        if word_count > 1000:
            tags += ",long-form"
        if ".pdf" in file_name.lower():
            tags += ",pdf"
            
        print(f"Extracted metadata: word_count={word_count}, tags={tags}")
        
        # 3. Stream metadata into BigQuery
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
        dataset_id = os.environ.get("BQ_DATASET", "document_pipeline")
        table_id = os.environ.get("BQ_TABLE", "document_metadata")
        
        bq_cli = get_bigquery_client()
        # Fallback if GOOGLE_CLOUD_PROJECT isn't set, use BQ client's project
        project_to_use = project_id or bq_cli.project
        
        table_ref = f"{project_to_use}.{dataset_id}.{table_id}"
        
        rows_to_insert = [
            {
                "filename": file_name,
                "date": datetime.datetime.utcnow().isoformat(),
                "tags": tags,
                "word_count": word_count
            }
        ]
        
        errors = bq_cli.insert_rows_json(table_ref, rows_to_insert)
        if errors == []:
            print(f"Successfully inserted metadata for {file_name} into {table_ref}")
        else:
            print(f"Encountered errors while inserting rows: {errors}")
            return "Internal Server Error during BQ insertion", 500

    except Exception as e:
        print(f"Error processing {file_name}: {e}")
        # Returning 500 will cause Pub/Sub to retry the delivery
        return "Internal Server Error", 500

    return "Success", 200

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
