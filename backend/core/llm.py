import os
import yaml
import asyncio
import time
import litellm
from typing import Any

# Load config once
config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "config.yaml")
with open(config_path, "r") as f:
    config = yaml.safe_load(f)

LLM_CONFIG = config.get("llm", {})
MODEL_CHAIN = LLM_CONFIG.get("model_chain", [])
MAX_RETRIES = LLM_CONFIG.get("max_retries", 4)
BASE_BACKOFF = LLM_CONFIG.get("base_backoff_s", 1.0)
TIMEOUT = LLM_CONFIG.get("request_timeout_s", 60)

async def acompletion(*args, fallback_enabled: bool = True, **kwargs) -> Any:
    """
    Wraps litellm.acompletion to provide fallback chaining and retries.
    If fallback_enabled is True, it will attempt each model in MODEL_CHAIN in order.
    Retries apply across the whole chain.
    """
    chain = MODEL_CHAIN if fallback_enabled and MODEL_CHAIN else [kwargs.get("model", MODEL_CHAIN[0] if MODEL_CHAIN else "gpt-4o-mini")]

    start_time = time.time()
    
    for attempt in range(1, MAX_RETRIES + 1):
        model_idx = (attempt - 1) % len(chain)
        model = chain[model_idx]
        kwargs["model"] = model
        
        try:
            response = await asyncio.wait_for(
                litellm.acompletion(*args, **kwargs),
                timeout=TIMEOUT
            )
            
            # Attach metadata directly to the litellm ModelResponse object
            response._meta_model_used = model
            response._meta_attempt_count = attempt
            response._meta_wall_time = time.time() - start_time
            return response
            
        except Exception as e:
            if attempt == MAX_RETRIES:
                raise e
            
            sleep_time = BASE_BACKOFF * (2 ** (attempt - 1))
            await asyncio.sleep(sleep_time)

    raise Exception("Failed to get completion")
