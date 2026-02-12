"""
AgriCopilot - AI Service
Handles multimodal vision and reasoning using Gemini 1.5 Flash.
"""

import os
import json
import logging
import google.generativeai as genai

logger = logging.getLogger(__name__)

def initialize_gemini():
    """Initialize the Gemini API client."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY environment variable is missing.")
    genai.configure(api_key=api_key)

def chat_with_agronomist(user_message: str) -> str:
    """Gemini-powered interactive Q&A for preventative farming advice."""
    try:
        model = genai.GenerativeModel('gemini-2.5-flash')
        prompt = f"""
        You are an expert, empathetic agronomist advising a smallholder farmer in India.
        Keep your advice highly practical, simple, and concise (under 3-4 sentences). 
        Farmer says: "{user_message}"
        """
        response = model.generate_content(prompt)
        return response.text.strip()
    except Exception as e:
        logger.error(f"Chatbot error: {e}")
        return "I'm having trouble connecting right now. Please try asking again later."

def analyze_crop_image(image_bytes: bytes, mime_type: str, mode: str = "field") -> dict:
    """Handles both Field Diagnosis and Post-Harvest Crate Checks."""
    try:
        model = genai.GenerativeModel('gemini-2.5-flash')
        
        if mode == "crate":
            # Smart Crate Check Prompt
            prompt = """
            You are an AI post-harvest quality inspector. Analyze this crate of harvested crops for rot, damage, or spoilage before transport.
            Return ONLY a valid JSON object:
            - "disease_name": The specific type of rot or damage (or "Healthy" if none).
            - "severity_score": An integer 0-100 estimating the percentage of the crate affected.
            - "confidence_level": "High", "Medium", or "Low".
            - "affected_crop_part": "Harvested Produce".
            - "symptoms": A list of visual signs of rot/damage.
            - "treatment_advice": Actionable sorting/storage advice (e.g., "Remove 15% rotting tomatoes immediately to prevent spread during transport").
            """
        else:
            # Field Prompt (Distinguishing biological vs nutrient issues)
            prompt = """
            You are an expert agronomist AI. Analyze this crop image and provide a highly structured JSON response. 
            Crucially, you must distinguish between biological infections (pests/diseases) and mineral/nutrient deficiencies (soil hunger).
            
            Return ONLY a valid JSON object with the following keys:
            - "disease_name": The specific name of the disease, pest, or nutrient deficiency.
            - "severity_score": An integer from 0 to 100 representing the severity.
            - "confidence_level": "High", "Medium", or "Low".
            - "affected_crop_part": E.g., "Leaves", "Stem", "Fruit".
            - "symptoms": A list of 2-4 strings describing visual symptoms.
            - "treatment_advice": Actionable treatment advice, including a rough budget estimate for required pesticides or fertilizers.
            """
            
        image_part = {
            "mime_type": mime_type,
            "data": image_bytes
        }
        
        response = model.generate_content([prompt, image_part])
        response_text = response.text.strip()
        
        if response_text.startswith("```json"):
            response_text = response_text[7:-3].strip()
            
        return json.loads(response_text)
        
    except Exception as e:
        logger.error(f"Gemini API Error: {e}")
        raise ValueError(f"Failed to analyze image with AI: {str(e)}")

def get_demo_diagnosis() -> dict:
    """Fallback demo data if the API key is missing."""
    return {
        "disease_name": "Nitrogen Deficiency (Nutrient Issue)",
        "severity_score": 65,
        "confidence_level": "High",
        "affected_crop_part": "Lower Leaves",
        "symptoms": [
            "Yellowing of older leaves (Chlorosis)",
            "Stunted plant growth",
            "Pale green overall appearance"
        ],
        "treatment_advice": "Apply a nitrogen-rich fertilizer (e.g., Urea or Ammonium Nitrate). Estimated cost: ₹800 - ₹1200 per acre."
    }