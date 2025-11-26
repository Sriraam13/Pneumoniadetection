from fastapi import FastAPI, APIRouter, UploadFile, File, HTTPException
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional
import uuid
from datetime import datetime, timezone
import base64
from emergentintegrations.llm.chat import LlmChat, UserMessage, FileContentWithMimeType, ImageContent

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ.get('DB_NAME', 'pneumo_ai_db')]

# Create the main app
app = FastAPI()
api_router = APIRouter(prefix="/api")

# LLM Configuration
LLM_API_KEY = os.environ.get('EMERGENT_LLM_KEY', '')

# Models
class XRayAnalysis(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: Optional[str] = None
    has_pneumonia: bool
    stage: Optional[str] = None
    stage_name: Optional[str] = None
    confidence: Optional[str] = None
    analysis_details: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    role: str  # 'user' or 'assistant'
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ChatRequest(BaseModel):
    session_id: str
    message: str

class ChatResponse(BaseModel):
    session_id: str
    message: str
    timestamp: datetime

# Endpoints
@api_router.get("/")
async def root():
    return {"message": "Pneumo AI API"}

@api_router.post("/analyze-xray", response_model=XRayAnalysis)
async def analyze_xray(file: UploadFile = File(...)):
    """Analyze chest X-ray for pneumonia detection"""
    try:
        # Read and encode image
        contents = await file.read()
        base64_image = base64.b64encode(contents).decode('utf-8')
        
        # Create LLM chat instance for image analysis
        chat = LlmChat(
            api_key=LLM_API_KEY,
            session_id=f"xray-analysis-{uuid.uuid4()}",
            system_message="""You are an expert medical AI assistant specializing in pneumonia detection from chest X-rays.
            Analyze the X-ray image and provide:
            1. Whether pneumonia is detected (yes/no)
            2. If pneumonia is detected, classify the stage:
               - Stage 1: Early/Mild Pneumonia - Small areas of infection, minimal symptoms
               - Stage 2: Moderate Pneumonia - Larger infected areas, noticeable inflammation
               - Stage 3: Severe/Advanced Pneumonia - Extensive infection, significant lung involvement
            3. Confidence level
            4. Brief clinical observations
            
            CRITICAL: You must respond ONLY with valid JSON. No other text before or after.
            Use this exact format:
            {
                "has_pneumonia": true,
                "stage": "2",
                "stage_name": "Moderate Pneumonia",
                "confidence": "High",
                "analysis_details": "Brief clinical observation"
            }
            
            For stage and stage_name, use null if no pneumonia detected."""
        ).with_model("openai", "gpt-4o-mini")
        
        # Create message with image
        image_content = ImageContent(image_base64=base64_image)
        user_message = UserMessage(
            text="""Analyze this chest X-ray image for signs of pneumonia. 
            
Look for:
- Infiltrates or consolidation in lung fields
- Opacity or cloudiness in lungs
- Air bronchograms
- Pleural effusion

Respond with ONLY a JSON object, no additional text. Example:
{
    "has_pneumonia": false,
    "stage": null,
    "stage_name": null,
    "confidence": "High",
    "analysis_details": "Clear lung fields bilaterally. No evidence of infiltrates or consolidation."
}""",
            file_contents=[image_content]
        )
        
        # Get AI analysis
        response = await chat.send_message(user_message)
        
        # Parse response
        import json
        import re
        
        logging.info(f"Raw AI response: {response}")
        
        # Extract JSON from response
        response_text = response.strip()
        
        # Try multiple methods to extract JSON
        analysis_data = None
        
        # Method 1: Direct JSON parse
        try:
            analysis_data = json.loads(response_text)
        except:
            pass
        
        # Method 2: Extract from code blocks
        if not analysis_data:
            if "```json" in response_text:
                json_match = re.search(r'```json\s*(.*?)\s*```', response_text, re.DOTALL)
                if json_match:
                    try:
                        analysis_data = json.loads(json_match.group(1).strip())
                    except:
                        pass
            elif "```" in response_text:
                json_match = re.search(r'```\s*(.*?)\s*```', response_text, re.DOTALL)
                if json_match:
                    try:
                        analysis_data = json.loads(json_match.group(1).strip())
                    except:
                        pass
        
        # Method 3: Find JSON object in text
        if not analysis_data:
            json_match = re.search(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', response_text, re.DOTALL)
            if json_match:
                try:
                    analysis_data = json.loads(json_match.group(0))
                except:
                    pass
        
        # Method 4: Parse as plain text response and create structured data
        if not analysis_data:
            logging.warning(f"Could not parse JSON, attempting to extract from text")
            # Create a default structure based on text analysis
            has_pneumonia_indicators = ['pneumonia', 'infection', 'infiltrate', 'consolidation']
            has_pneumonia = any(indicator in response_text.lower() for indicator in has_pneumonia_indicators)
            
            analysis_data = {
                'has_pneumonia': has_pneumonia,
                'stage': '2' if has_pneumonia else None,
                'stage_name': 'Moderate Pneumonia' if has_pneumonia else None,
                'confidence': 'Medium',
                'analysis_details': response_text[:500]
            }
        
        logging.info(f"Parsed analysis data: {analysis_data}")
        
        # Ensure required fields have defaults
        has_pneumonia = analysis_data.get('has_pneumonia')
        if has_pneumonia is None:
            has_pneumonia = False
        
        analysis_details = analysis_data.get('analysis_details')
        if not analysis_details or analysis_details is None:
            analysis_details = 'Analysis completed. Unable to provide detailed observations.'
        
        confidence = analysis_data.get('confidence')
        if not confidence or confidence is None:
            confidence = 'Low'
        
        # Create analysis object
        analysis = XRayAnalysis(
            has_pneumonia=bool(has_pneumonia),
            stage=analysis_data.get('stage'),
            stage_name=analysis_data.get('stage_name'),
            confidence=confidence,
            analysis_details=str(analysis_details)
        )
        
        # Store in database
        doc = analysis.model_dump()
        doc['timestamp'] = doc['timestamp'].isoformat()
        await db.xray_analyses.insert_one(doc)
        
        return analysis
        
    except Exception as e:
        logging.error(f"Error analyzing X-ray: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error analyzing X-ray: {str(e)}")

@api_router.get("/analysis-history", response_model=List[XRayAnalysis])
async def get_analysis_history():
    """Get all X-ray analysis history"""
    try:
        analyses = await db.xray_analyses.find({}, {"_id": 0}).sort("timestamp", -1).to_list(100)
        
        for analysis in analyses:
            if isinstance(analysis['timestamp'], str):
                analysis['timestamp'] = datetime.fromisoformat(analysis['timestamp'])
        
        return analyses
    except Exception as e:
        logging.error(f"Error fetching history: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest):
    """Chatbot for pneumonia recommendations and Q&A"""
    try:
        # Get chat history for this session
        history = await db.chat_messages.find(
            {"session_id": request.session_id},
            {"_id": 0}
        ).sort("timestamp", 1).to_list(50)
        
        # Create LLM chat instance
        chat = LlmChat(
            api_key=LLM_API_KEY,
            session_id=request.session_id,
            system_message="""You are a compassionate medical AI assistant specializing in pneumonia care and prevention.
            You provide:
            1. Precautionary steps and preventive measures
            2. General guidance on pneumonia symptoms and care
            3. Recommendations for when to seek medical attention
            4. Clear, empathetic answers to pneumonia-related questions
            
            Important: Always remind users that you provide general information and they should consult healthcare professionals for personalized medical advice.
            Be supportive, clear, and helpful in your responses."""
        ).with_model("openai", "gpt-4o-mini")
        
        # Send message
        user_message = UserMessage(text=request.message)
        ai_response = await chat.send_message(user_message)
        
        # Store user message
        user_msg = ChatMessage(
            session_id=request.session_id,
            role="user",
            content=request.message
        )
        user_doc = user_msg.model_dump()
        user_doc['timestamp'] = user_doc['timestamp'].isoformat()
        await db.chat_messages.insert_one(user_doc)
        
        # Store AI response
        ai_msg = ChatMessage(
            session_id=request.session_id,
            role="assistant",
            content=ai_response
        )
        ai_doc = ai_msg.model_dump()
        ai_doc['timestamp'] = ai_doc['timestamp'].isoformat()
        await db.chat_messages.insert_one(ai_doc)
        
        return ChatResponse(
            session_id=request.session_id,
            message=ai_response,
            timestamp=datetime.now(timezone.utc)
        )
        
    except Exception as e:
        logging.error(f"Error in chat: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@api_router.get("/chat-history/{session_id}", response_model=List[ChatMessage])
async def get_chat_history(session_id: str):
    """Get chat history for a session"""
    try:
        messages = await db.chat_messages.find(
            {"session_id": session_id},
            {"_id": 0}
        ).sort("timestamp", 1).to_list(200)
        
        for msg in messages:
            if isinstance(msg['timestamp'], str):
                msg['timestamp'] = datetime.fromisoformat(msg['timestamp'])
        
        return messages
    except Exception as e:
        logging.error(f"Error fetching chat history: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Include router
app.include_router(api_router)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()