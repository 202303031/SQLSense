#!/usr/bin/env python3
import os
import sys
import httpx
import yaml
import subprocess
from dotenv import load_dotenv

def get_groq_models(api_key: str) -> set:
    try:
        response = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10.0
        )
        response.raise_for_status()
        return {item["id"] for item in response.json().get("data", [])}
    except Exception as e:
        print(f"Failed to fetch Groq models: {e}")
        return set()

def get_gemini_models(api_key: str) -> set:
    try:
        response = httpx.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
            timeout=10.0
        )
        response.raise_for_status()
        models = set()
        for item in response.json().get("models", []):
            name = item.get("name", "")
            if name.startswith("models/"):
                name = name[len("models/"):]
            models.add(name)
        return models
    except Exception as e:
        print(f"Failed to fetch Gemini models: {e}")
        return set()

def get_ollama_models() -> set:
    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            check=True
        )
        models = set()
        for line in result.stdout.strip().split("\n")[1:]:
            if line.strip():
                model_name = line.split()[0]
                models.add(model_name)
        return models
    except FileNotFoundError:
        return set()
    except Exception:
        return set()

def main():
    # Load env vars
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))
    
    groq_key = os.getenv("GROQ_API_KEY")
    google_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    
    print("--- LIVE PROVIDER MODELS ---")
    
    live_models = {"groq": set(), "gemini": set(), "ollama": set()}
    provider_status = {"groq": "OK", "gemini": "OK", "ollama": "OK"}
    
    if groq_key:
        print("\nFetching Groq models...")
        models = get_groq_models(groq_key)
        if not models:
            provider_status["groq"] = "PROVIDER UNREACHABLE"
        else:
            live_models["groq"] = models
            for m in sorted(models):
                print(f"  - {m}")
    else:
        print("\nSkipping Groq: GROQ_API_KEY not set")
        provider_status["groq"] = "SKIPPED (NO KEY)"

    if google_key:
        print("\nFetching Gemini models...")
        models = get_gemini_models(google_key)
        if not models:
            provider_status["gemini"] = "PROVIDER UNREACHABLE"
        else:
            live_models["gemini"] = models
            for m in sorted(models):
                print(f"  - {m}")
    else:
        print("\nSkipping Gemini: GOOGLE_API_KEY not set")
        provider_status["gemini"] = "SKIPPED (NO KEY)"

    print("\nFetching Ollama models...")
    models = get_ollama_models()
    if models:
        live_models["ollama"] = models
        for m in sorted(models):
            print(f"  - {m}")
    else:
        provider_status["ollama"] = "PROVIDER UNREACHABLE OR NOT INSTALLED"

    print("\n--- CHECKING CONFIGURED MODELS ---")
    config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")
    
    try:
        with open(config_path, "r") as f:
            config = yaml.safe_load(f)
    except Exception as e:
        print(f"Failed to load config.yaml: {e}")
        sys.exit(1)
        
    llm_config = config.get("llm", {})
    model_chain = llm_config.get("model_chain", [])
    
    # Handle legacy config
    if not model_chain and "model" in config:
        model_val = config["model"].get("name")
        if model_val:
            model_chain = [model_val]
            
    if not model_chain:
        print("No model_chain found in config.yaml")
        sys.exit(0)

    any_not_found = False
    
    for configured_model in model_chain:
        parts = configured_model.split("/", 1)
        if len(parts) == 2:
            provider, model_id = parts
        else:
            provider, model_id = "unknown", configured_model
            
        status = "OK"
        if provider in provider_status and provider_status[provider] != "OK":
            status = provider_status[provider]
            if "SKIPPED" in status:
                status = "NOT FOUND (PROVIDER KEY MISSING)"
        elif provider in live_models:
            if model_id not in live_models[provider]:
                status = "NOT FOUND"
                any_not_found = True
        else:
            status = "NOT FOUND (UNKNOWN PROVIDER)"
            any_not_found = True
            
        print(f"{configured_model}: {status}")

    if any_not_found:
        print("\nError: One or more configured models are NOT FOUND.")
        sys.exit(1)

if __name__ == "__main__":
    main()
