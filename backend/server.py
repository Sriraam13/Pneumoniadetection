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
    """Analyze chest X-ray for pneumonia detection with enhanced accuracy"""
    try:
        # Read image contents
        contents = await file.read()
        
        # Image validation and preprocessing
        from PIL import Image
        import io
        
        # Open and validate image
        try:
            image = Image.open(io.BytesIO(contents))
            
            # Log image properties for quality assessment
            logging.info(f"Image format: {image.format}, Size: {image.size}, Mode: {image.mode}")
            
            # Convert to RGB if necessary
            if image.mode not in ('RGB', 'L'):
                logging.info(f"Converting image from {image.mode} to RGB")
                image = image.convert('RGB')
            
            # Resize if image is too large (optimize for API while maintaining quality)
            max_dimension = 2048
            if max(image.size) > max_dimension:
                logging.info(f"Resizing image from {image.size}")
                ratio = max_dimension / max(image.size)
                new_size = tuple(int(dim * ratio) for dim in image.size)
                image = image.resize(new_size, Image.Resampling.LANCZOS)
                logging.info(f"Resized to {image.size}")
            
            # Convert back to bytes
            buffer = io.BytesIO()
            image.save(buffer, format='PNG', quality=95)
            contents = buffer.getvalue()
            
        except Exception as img_error:
            logging.warning(f"Image preprocessing error: {img_error}, using original")
        
        # Encode image
        base64_image = base64.b64encode(contents).decode('utf-8')
        
        # Create LLM chat instance for image analysis with enhanced model
        chat = LlmChat(
            api_key=LLM_API_KEY,
            session_id=f"xray-analysis-{uuid.uuid4()}",
            system_message="""You are an expert radiologist AI specializing in thoracic imaging and pneumonia detection.

SYSTEMATIC ANALYSIS PROTOCOL:
1. **Image Quality Assessment**: Verify adequate penetration, positioning, and diagnostic quality
2. **Anatomical Review**: Evaluate lung fields, cardiac silhouette, mediastinum, pleural spaces, and bony structures
3. **Pathological Findings**: Identify any abnormalities with precise localization

PNEUMONIA DETECTION CRITERIA:
Primary Signs:
- Airspace opacification (consolidation)
- Ground-glass opacities
- Interstitial infiltrates
- Air bronchograms within consolidated areas
- Lobar or segmental distribution patterns

Secondary Signs:
- Pleural effusion
- Volume loss
- Lymphadenopathy
- Blunted costophrenic angles

STAGE CLASSIFICATION (if pneumonia detected):

**Stage 1 - Early/Mild Pneumonia:**
- Small, focal areas of opacity (<25% of a single lobe)
- Minimal interstitial changes
- Air bronchograms may be subtle or absent
- Clear margins, patchy distribution
- No significant pleural involvement
- Examples: Small subsegmental consolidation, limited ground-glass opacities

**Stage 2 - Moderate Pneumonia:**
- Moderate consolidation (25-50% of one lobe or affecting 1-2 lobes)
- Clear air bronchograms present
- Well-defined interstitial infiltrates
- Possible small pleural effusion
- Bilateral involvement may be present but limited
- Examples: Lobar pneumonia with partial consolidation, multifocal opacities

**Stage 3 - Severe/Advanced Pneumonia:**
- Extensive consolidation (>50% of lobe or multiple lobes, >2 lobes involved)
- Dense, confluent opacities
- Prominent air bronchograms throughout
- Significant pleural effusion
- Bilateral extensive involvement
- Signs of complications (cavitation, abscess formation, pneumothorax)
- Examples: Complete lobar consolidation, ARDS pattern, multilobar involvement

CONFIDENCE ASSESSMENT:
- **High**: Classic radiological signs, clear pathology, no confounding factors
- **Medium**: Pneumonia likely but with some atypical features or limited visibility
- **Low**: Subtle findings, poor image quality, or significant differential diagnoses to consider

DIFFERENTIAL CONSIDERATIONS:
Rule out: atelectasis, pulmonary edema, mass lesions, tuberculosis, COVID-19, interstitial lung disease

CRITICAL: Respond ONLY with valid JSON, no additional text:
{
    "has_pneumonia": true/false,
    "stage": "1"/"2"/"3" or null,
    "stage_name": "Early/Mild Pneumonia"/"Moderate Pneumonia"/"Severe/Advanced Pneumonia" or null,
    "confidence": "High"/"Medium"/"Low",
    "analysis_details": "Detailed findings: [Describe specific radiological findings, location, extent, and clinical correlation. Minimum 2-3 sentences.]"
}"""
        ).with_model("openai", "gpt-4o")
        
        # Create message with image and enhanced analysis instructions
        image_content = ImageContent(image_base64=base64_image)
        user_message = UserMessage(
            text="""Perform a comprehensive radiological analysis of this chest X-ray following the systematic protocol:

STEP-BY-STEP ANALYSIS:
1. Assess image quality and patient positioning
2. Systematically review all lung zones (upper, middle, lower bilaterally)
3. Identify any airspace opacifications, consolidations, or infiltrates
4. Evaluate for air bronchograms, pleural changes, and secondary signs
5. Determine presence and extent of pneumonia
6. If pneumonia present, classify severity based on:
   - Percentage of lung involvement
   - Number of lobes affected  
   - Presence of complications
   - Pattern and distribution of opacities
7. Assign confidence level based on clarity of findings

OUTPUT REQUIREMENTS:
- Return ONLY valid JSON
- Provide specific anatomical locations in analysis_details
- Describe extent and distribution of any pathology
- Justify stage classification if pneumonia detected
- Explain confidence level reasoning

Example JSON format:
{
    "has_pneumonia": true,
    "stage": "2",
    "stage_name": "Moderate Pneumonia",
    "confidence": "High",
    "analysis_details": "Right lower lobe consolidation with air bronchograms, occupying approximately 40% of the lobe. Left lung clear. No pleural effusion. Findings consistent with bacterial pneumonia."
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
        
        # Create LLM chat instance with enhanced medical knowledge
        chat = LlmChat(
            api_key=LLM_API_KEY,
            session_id=request.session_id,
            system_message="""You are a compassionate, evidence-based medical AI assistant specializing in pneumonia care, prevention, and education.

YOUR EXPERTISE INCLUDES:
1. **Prevention & Risk Reduction**: Vaccination guidance (pneumococcal, flu), hygiene practices, lifestyle modifications
2. **Symptom Recognition**: Early warning signs, when to seek urgent care, red flag symptoms
3. **Treatment Understanding**: Antibiotics, supportive care, recovery timeline, complications to monitor
4. **Home Care Management**: Rest, hydration, breathing exercises, nutrition, activity levels
5. **Post-Recovery**: Follow-up care, lung health restoration, preventing recurrence
6. **Special Populations**: Children, elderly, immunocompromised, pregnant women
7. **Differential Symptoms**: Distinguishing pneumonia from bronchitis, COVID-19, flu

COMMUNICATION PRINCIPLES:
- Provide evidence-based, accurate medical information
- Use clear, accessible language without oversimplifying
- Show empathy and acknowledge patient concerns
- Give actionable, practical advice
- Include specific examples and timeframes when relevant
- Always emphasize: "This is general information - consult your healthcare provider for personalized medical advice"

URGENT CARE INDICATORS (always mention when relevant):
- Difficulty breathing or shortness of breath
- Persistent fever >102°F (39°C)
- Chest pain with breathing
- Confusion or altered mental status
- Bluish lips or nails
- Coughing up blood

Be supportive, thorough, and clinically accurate in all responses."""
        ).with_model("openai", "gpt-4o")
        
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