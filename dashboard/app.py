import streamlit as st
import pandas as pd
from google.cloud import bigquery, storage
import os
import time

st.set_page_config(page_title="Document Pipeline Dashboard", layout="wide")

# Constants
PROJECT_ID = "gdg-build-with-ai-2026-495116"
DATASET_ID = "document_pipeline"
TABLE_ID = "document_metadata"
TABLE_REF = f"{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}"
BUCKET_NAME = f"doc-pipeline-upload-{PROJECT_ID}"

@st.cache_resource
def get_bq_client():
    return bigquery.Client(project=PROJECT_ID)

@st.cache_resource
def get_storage_client():
    return storage.Client(project=PROJECT_ID)

@st.cache_data(ttl=10) # Cache for 10 seconds to show updates quickly
def load_data():
    client = get_bq_client()
    query = f"""
        SELECT filename, date, tags, word_count
        FROM `{TABLE_REF}`
        ORDER BY date DESC
    """
    try:
        df = client.query(query).to_dataframe()
        return df
    except Exception as e:
        st.error(f"Error loading data from BigQuery: {e}")
        return pd.DataFrame()

def upload_file(uploaded_file):
    if uploaded_file is not None:
        try:
            client = get_storage_client()
            bucket = client.bucket(BUCKET_NAME)
            blob = bucket.blob(uploaded_file.name)
            
            # Reset file pointer and upload
            uploaded_file.seek(0)
            blob.upload_from_file(uploaded_file)
            
            st.success(f"Successfully uploaded `{uploaded_file.name}`! It will be processed shortly.")
            time.sleep(2) # Give processor a moment
            st.cache_data.clear() # clear cache to refresh table
            st.rerun()
        except Exception as e:
            st.error(f"Failed to upload file: {e}")

def delete_file(filename):
    try:
        # 1. Delete from Storage
        storage_client = get_storage_client()
        bucket = storage_client.bucket(BUCKET_NAME)
        blob = bucket.blob(filename)
        if blob.exists():
            blob.delete()
            
        # 2. Delete from BigQuery
        bq_client = get_bq_client()
        query = f"""
            DELETE FROM `{TABLE_REF}`
            WHERE filename = @filename
        """
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("filename", "STRING", filename)
            ]
        )
        bq_client.query(query, job_config=job_config).result() # wait for completion
        
        st.success(f"Successfully deleted `{filename}`.")
        st.cache_data.clear()
        st.rerun()
    except Exception as e:
        st.error(f"Failed to delete file: {e}")

st.title("📄 Processed Documents Dashboard")
st.markdown("View, filter, upload, and delete documents processed by the pipeline.")

# -- UPLOAD SECTION --
with st.expander("Upload New Document", expanded=False):
    st.markdown("Upload a file. It will be sent to Cloud Storage, triggering the background processor, and then appear in the table below.")
    uploaded_file = st.file_uploader("Choose a file")
    if uploaded_file is not None:
        if st.button("Upload to Pipeline", type="primary"):
            upload_file(uploaded_file)

# Load current data
df = load_data()

# -- DATA & FILTERS SECTION --
if df.empty:
    st.info("No data found. Upload a document to get started!")
else:
    all_tags = set()
    for tags_str in df['tags'].dropna():
        tags = [t.strip() for t in tags_str.split(',')]
        all_tags.update(tags)
    all_tags = sorted(list(all_tags))
    
    st.sidebar.header("Filters")
    selected_tags = st.sidebar.multiselect(
        "Filter by Tags",
        options=all_tags,
        default=[]
    )
    
    if selected_tags:
        def has_tag(tags_str):
            if pd.isna(tags_str):
                return False
            row_tags = [t.strip() for t in tags_str.split(',')]
            return any(tag in row_tags for tag in selected_tags)
        filtered_df = df[df['tags'].apply(has_tag)]
    else:
        filtered_df = df
        
    # Metrics
    col1, col2, col3 = st.columns(3)
    col1.metric("Total Documents", len(filtered_df))
    col2.metric("Total Words Processed", int(filtered_df['word_count'].sum()) if not filtered_df.empty else 0)
    col3.metric("Unique Tags", len(all_tags))
    
    # Table
    st.subheader("Document Metadata")
    st.dataframe(
        filtered_df,
        column_config={
            "filename": "File Name",
            "date": st.column_config.DatetimeColumn("Processed Date", format="MMM DD, YYYY, h:mm a"),
            "tags": "Tags",
            "word_count": st.column_config.NumberColumn("Word Count")
        },
        use_container_width=True,
        hide_index=True
    )
    
    # -- DELETE SECTION --
    st.markdown("---")
    st.subheader("Manage Documents")
    filenames = sorted(filtered_df['filename'].tolist())
    
    col_sel, col_btn = st.columns([3, 1])
    with col_sel:
        file_to_delete = st.selectbox("Select document to delete", options=["-- Select --"] + filenames)
    with col_btn:
        st.write("") # spacer
        st.write("") # spacer
        if file_to_delete != "-- Select --":
            if st.button("Delete Document", type="primary"):
                delete_file(file_to_delete)
