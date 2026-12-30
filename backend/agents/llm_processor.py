"""
LLM Processing Agent - Process clipboard content with local LLM
"""
import json
import os
import re
import threading
import time
import requests
from datetime import datetime
from typing import Optional, Dict, Any

OLLAMA_URL = (os.getenv('OLLAMA_URL') or 'http://localhost:11434').rstrip('/')
if '://' not in OLLAMA_URL:
    OLLAMA_URL = f'http://{OLLAMA_URL}'  # As in Ollama's own OLLAMA_HOST
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL') or 'qwen3.5:4b'
AVAILABILITY_CHECK_SECONDS = 30

class LLMProcessor:
    """Process content with local LLM via Ollama"""
    
    def __init__(self, model: str = OLLAMA_MODEL, ollama_url: str = OLLAMA_URL):
        """
        Initialize LLM processor
        Args:
            model: Model to use
            ollama_url: URL to Ollama server
        """
        self.model = model
        self.ollama_url = ollama_url
        self.embedding_model = None
        self._embedding_lock = threading.Lock()  # The API answers several requests at once
        self._available = False
        self._told_missing_model = False
        self._next_availability_check = 0.0
    
    @property
    def available(self) -> bool:
        """Whether Ollama is reachable, rechecked every AVAILABILITY_CHECK_SECONDS"""
        now = time.monotonic()
        if now >= self._next_availability_check:
            self._available = self._check_ollama()
            self._next_availability_check = now + AVAILABILITY_CHECK_SECONDS
        return self._available
    
    def _check_ollama(self) -> bool:
        """Check if Ollama is running and has the model"""
        try:
            response = requests.get(f"{self.ollama_url}/api/tags", timeout=2)
            if response.status_code != 200:
                return False
            models = [model.get('name') for model in response.json().get('models', [])]
        except (requests.RequestException, OSError, ValueError):
            return False
        if self.model in models or f'{self.model}:latest' in models:
            return True
        if not self._told_missing_model:
            self._told_missing_model = True
            print(f"Warning: Ollama does not have the model {self.model}, so there are no summaries. "
                  f"Run: ollama pull {self.model}")
        return False

    def _call_ollama(self, prompt: str, temperature: float = 0.7) -> Optional[str]:
        """Call Ollama API"""
        try:
            response = requests.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    # Thinking models like qwen3.5 otherwise spend ~20 s reasoning per call
                    "think": False,
                    "options": {"temperature": temperature}
                },
                timeout=60
            )
            
            if response.status_code == 200:
                result = response.json()
                return result.get('response', '').strip()
        except Exception as e:
            print(f"Error calling Ollama: {e}")
            self._next_availability_check = 0.0  # It may be gone, so look before the next call
        
        return None
    
    def summarize_content(self, content: str, max_length: int = 150) -> Optional[str]:
        """Summarize clipboard content"""
        if not self.available:
            return None
        
        prompt = f"""Summarize the following text in one short sentence, {max_length} characters or less.
Reply with the summary only:

{content[:2000]}

Summary:"""
        
        result = self._call_ollama(prompt, temperature=0.5)
        # Small models like to add how long the summary is
        return re.sub(r'\s*\(\d+ char\w*\)\s*$', '', result)[:max_length] if result else None
    
    def generate_embedding(self, text: str) -> Optional[list]:
        """Generate the vector embedding of a text for semantic search"""
        embeddings = self.generate_embeddings([text])
        return embeddings[0] if embeddings else None

    def generate_embeddings(self, texts: list) -> Optional[list]:
        """Generate many embeddings at once, which is much faster than one by one"""
        try:
            from sentence_transformers import SentenceTransformer
            
            with self._embedding_lock:
                if not self.embedding_model:
                    try:
                        # Without this it asks huggingface.co at each start, for minutes when there is no network
                        self.embedding_model = SentenceTransformer('all-MiniLM-L6-v2', local_files_only=True)
                        if self.embedding_model.max_seq_length != 256:
                            raise OSError('Downloaded without its settings, as the network came back halfway')
                    except Exception:  # Not downloaded yet, or not all of it
                        self.embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
            
            # The model reads only the first 200 words or so, but splits up all it gets: gigabytes for a copy of 20 MB
            return self.embedding_model.encode([text.lstrip()[:10_000] for text in texts]).tolist()
        except Exception as e:
            print(f"Error generating embedding: {e}")
            return None
    
    def extract_tags(self, content: str) -> Optional[list]:
        """Extract relevant tags from content"""
        if not self.available:
            return None
        
        prompt = f"""Extract 3-5 relevant tags for this text.

Text: {content[:500]}

Respond ONLY with a JSON array of tags:
["tag1", "tag2", "tag3"]"""
        
        result = self._call_ollama(prompt, temperature=0.3)
        if not result:
            return None
        # Small models sometimes escape the quotes or put a code fence around the list
        array = re.search(r'\[.*\]', result.replace('\\"', '"'), re.DOTALL)
        text = array.group() if array else f'[{result}]'
        try:
            tags = [tag.strip() for tag in json.loads(text) if isinstance(tag, str)]
        except ValueError:
            tags = [tag.strip(' \n[]"\'`') for tag in text.split(',')]
        return [tag for tag in tags if 0 < len(tag) < 40][:5]

    def process_text_event(self, content: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Process a clipboard text event"""
        result = {
            'raw_content': content,
            'timestamp': datetime.utcnow(),
            'processed': {}
        }
        
        if not self.available:
            return result
        
        # Summarize
        summary = self.summarize_content(content)
        if summary:
            result['processed']['summary'] = summary
        
        # Extract tags
        tags = self.extract_tags(content)
        if tags is not None:
            result['processed']['tags'] = tags
        
        return result
