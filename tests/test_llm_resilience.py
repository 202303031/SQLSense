import asyncio
import os
import sys
from dotenv import load_dotenv

# Ensure backend can be imported
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(__file__))))

from backend.core.llm import acompletion
import backend.core.llm as llm_module

async def main():
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))
    
    # Force a bad model chain for testing:
    # 1. Unknown provider / bad key
    # 2. Gemini model that is currently 503ing (gemini-3.6-flash or 2.5)
    # 3. Live Groq model
    llm_module.MODEL_CHAIN = [
        "openai/gpt-4o",
        "gemini/gemini-3.6-flash",
        "groq/qwen/qwen3.6-27b"
    ]
    
    print("Testing resilience with chain:")
    for m in llm_module.MODEL_CHAIN:
        print(f"  - {m}")
        
    print("\nExecuting query...")
    
    try:
        response = await acompletion(
            messages=[{"role": "user", "content": "What is 2+2?"}],
            temperature=0.1,
            fallback_enabled=True
        )
        
        print("\nSUCCESS!")
        print(f"Final response: {response.choices[0].message.content}")
        print(f"Model used: {response._meta_model_used}")
        print(f"Attempts: {response._meta_attempt_count}")
        print(f"Wall time: {response._meta_wall_time:.2f}s")
        
        if response._meta_model_used != "groq/qwen/qwen3.6-27b":
            print("WARNING: Did not fall back to the expected model!")
            sys.exit(1)
            
    except Exception as e:
        print(f"\nFAILED: {e}")
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(main())
