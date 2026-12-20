import os
import sys
import json
import requests
import streamlit as st
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# App configuration
st.set_page_config(
    page_title="OptiBot - OptiSigns Support",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom Premium Styling
st.markdown("""
<style>
    /* Custom background & typography styling */
    .stApp {
        background-color: #0e1117;
        color: #e0e6ed;
    }
    .main-title {
        font-family: 'Inter', sans-serif;
        font-weight: 800;
        font-size: 2.5rem;
        background: linear-gradient(45deg, #7b2ff7, #1187fc);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 0.2rem;
    }
    .sub-title {
        font-size: 1.1rem;
        color: #8892b0;
        margin-bottom: 2rem;
    }
    .sidebar-header {
        font-weight: 700;
        color: #7b2ff7;
        font-size: 1.2rem;
        margin-bottom: 1rem;
    }
    .status-connected {
        color: #00e676;
        font-weight: bold;
    }
    .status-disconnected {
        color: #ff1744;
        font-weight: bold;
    }
    .citation-container {
        background-color: #1a1f2c;
        border-radius: 8px;
        padding: 10px;
        border-left: 4px solid #7b2ff7;
        margin-top: 10px;
    }
    .citation-title {
        font-size: 0.85rem;
        font-weight: bold;
        color: #8892b0;
        text-transform: uppercase;
        margin-bottom: 5px;
    }
    
</style>
""", unsafe_allow_html=True)

from src.ai_integration.assistant import SYSTEM_PROMPT
from src.ai_integration.client import AIClient, AIError
from src.ai_integration.knowledge import read_knowledge

st.markdown('<div class="main-title">🤖 OptiBot Assistant</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-title">Customer Support Chatbot for OptiSigns.com</div>', unsafe_allow_html=True)
api_key = os.getenv("AI_API_KEY") or os.getenv("API_KEY")
try:
    knowledge = read_knowledge()
except (ValueError, OSError) as error:
    st.error(str(error))
    st.stop()

with st.sidebar:
    st.markdown("### Configuration & Status")
    st.write("API key: configured" if api_key else "API key: missing")
    model_name = st.text_input("Gemini model", os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    st.write(f"Knowledge Base: {len(knowledge['articles'])} documents")
    with st.expander("Document sources"):
        for article in knowledge["articles"].values():
            st.markdown(f"- [{article['title']}]({article['source_url']})")
    st.text_area("System prompt", SYSTEM_PROMPT, height=200, disabled=True)
    if st.button("Clear Chat History", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

if "messages" not in st.session_state:
    st.session_state.messages = []
if not api_key or not knowledge.get("store_name") or not knowledge["articles"]:
    st.info("Configure AI_API_KEY and run python -m src.load_knowledge first.")
    st.stop()

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

if prompt := st.chat_input("Ask OptiBot a question about OptiSigns..."):
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        try:
            with st.spinner("OptiBot is typing..."):
                result = AIClient(api_key).answer(
                    prompt, knowledge["store_name"], knowledge["articles"],
                    model_name, history=st.session_state.messages,
                )
            st.markdown(result["text"])
            st.session_state.messages.extend([
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": result["text"]},
            ])
        except (AIError, ValueError) as error:
            st.error(str(error))
