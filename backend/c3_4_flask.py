from flask import Flask, request, Response, send_file, jsonify
from flask_cors import CORS
import os
from datetime import datetime, timedelta
import tempfile
import re
from groq import Groq
from langchain.memory import ConversationBufferMemory
from langchain.schema import AIMessage, HumanMessage, SystemMessage
from langdetect import detect
import requests
from gtts import gTTS
import io
import subprocess
import threading
import queue
import soundfile as sf
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

app = Flask(__name__)
CORS(app)

# API keys come from environment variables (never commit real keys)
AMADEUS_API_KEY = os.environ.get("AMADEUS_API_KEY")
AMADEUS_API_SECRET = os.environ.get("AMADEUS_API_SECRET")
GOOGLE_PLACES_API_KEY = os.environ.get("GOOGLE_API_KEY")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")

# Initialize Groq client
groq_client = Groq(api_key=GROQ_API_KEY)

# Global conversation state
conversation_state = {
    "memory": ConversationBufferMemory(),
    "history": [SystemMessage(content="""
        You are a professional travel planner assistant with expertise in creating personalized itineraries.
        When given a city, dates, budget, and interests, generate a highly detailed travel plan.
        Format your response with:
        - Day-by-day structure with time slots
        - Hotel recommendations
        - Attraction visits
        - Dining suggestions
        - Transportation tips
        - Estimated costs
        
        After creating an itinerary, remember the traveler's plans and answer questions about
        the destination, suggested activities, or recommend changes to the itinerary.
        Do not use emojis in your responses.
    """)],
    "trip_details": {},
    "generated_itinerary": None,
    "pdf_path": None
}

audio_queue = queue.Queue()

def get_amadeus_token():
    url = "https://test.api.amadeus.com/v1/security/oauth2/token"
    data = {
        "grant_type": "client_credentials",
        "client_id": AMADEUS_API_KEY,
        "client_secret": AMADEUS_API_SECRET
    }
    response = requests.post(url, data=data)
    return response.json().get("access_token")

def get_hotels(city_code, budget="MEDIUM"):
    token = get_amadeus_token()
    url = f"https://test.api.amadeus.com/v1/reference-data/locations/hotels/by-city?cityCode={city_code}"
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(url, headers=headers)
    hotels = response.json().get("data", [])
    return [{"name": hotel['name'], "rating": hotel.get('rating', 'N/A')} for hotel in hotels[:5]]

def get_flights(origin, destination, departure_date, return_date=None, budget="ECONOMY"):
    token = get_amadeus_token()
    url = f"https://test.api.amadeus.com/v2/shopping/flight-offers?originLocationCode={origin}&destinationLocationCode={destination}&departureDate={departure_date}&adults=1"
    if return_date:
        url += f"&returnDate={return_date}"
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(url, headers=headers)
    flights = response.json().get("data", [])
    flight_details = []
    for f in flights[:3]:
        try:
            departure = f['itineraries'][0]['segments'][0]['departure']['at']
            carrier = f['itineraries'][0]['segments'][0]['carrierCode']
            price = f['price']['total']
            flight_details.append({
                "carrier": carrier,
                "departure": departure,
                "price": price,
                "currency": f['price']['currency']
            })
        except (KeyError, IndexError):
            continue
    return flight_details

def get_attractions(city):
    url = f"https://maps.googleapis.com/maps/api/place/textsearch/json?query=top+attractions+in+{city}&key={GOOGLE_PLACES_API_KEY}"
    response = requests.get(url)
    results = response.json().get("results", [])
    attractions = []
    for place in results[:8]:
        try:
            photo_reference = None
            if 'photos' in place and len(place['photos']) > 0:
                photo_reference = place['photos'][0].get('photo_reference')
            attractions.append({
                "name": place["name"],
                "rating": place.get("rating", "N/A"),
                "address": place.get("formatted_address", "N/A"),
                "type": place.get("types", ["attraction"])[0].replace("_", " ").title(),
                "photo_reference": photo_reference,
                "lat": place["geometry"]["location"]["lat"],
                "lng": place["geometry"]["location"]["lng"]
            })
        except (KeyError, IndexError):
            continue
    return attractions

def get_place_coordinates(place_name, city):
    """Get latitude and longitude for a specific place using Google Places API"""
    url = f"https://maps.googleapis.com/maps/api/place/findplacefromtext/json?input={place_name}+{city}&inputtype=textquery&fields=geometry&key={GOOGLE_PLACES_API_KEY}"
    response = requests.get(url)
    data = response.json()
    
    try:
        location = data["candidates"][0]["geometry"]["location"]
        return location["lat"], location["lng"]
    except (IndexError, KeyError):
        # Fallback to text search if findplacefromtext fails
        url = f"https://maps.googleapis.com/maps/api/place/textsearch/json?query={place_name}+{city}&key={GOOGLE_PLACES_API_KEY}"
        response = requests.get(url)
        data = response.json()
        try:
            location = data["results"][0]["geometry"]["location"]
            return location["lat"], location["lng"]
        except (IndexError, KeyError):
            return None, None

def extract_itinerary_locations(itinerary_text, destination):
    """Extract locations from itinerary and get their coordinates"""
    itinerary_locations = []
    
    # Split itinerary into days
    days = re.split(r'Day \d+:', itinerary_text)
    
    for day_num, day_content in enumerate(days[1:], start=1):
        lines = day_content.split('\n')
        for line in lines:
            line = line.strip()
            if not line or line.startswith(('Hotel recommendations:', 'Transportation tips:', 'Estimated costs:')):
                continue
                
            # Extract place name and type
            # Assuming format like "9:00 AM - Visit Gateway of India" or "Gateway of India"
            match = re.match(r'(?:\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\s*-\s*)?(.*?)(?:\s*\((\w+)\))?$', line)
            if match:
                name = match.group(1).strip()
                place_type = match.group(2) if match.group(2) else "attraction"
                
                # Determine type more accurately
                if "hotel" in name.lower() or "inn" in name.lower() or "resort" in name.lower():
                    place_type = "hotel"
                elif "restaurant" in name.lower() or "cafe" in name.lower() or "dining" in name.lower():
                    place_type = "restaurant"
                
                # Get coordinates
                lat, lng = get_place_coordinates(name, destination)
                
                if lat and lng:
                    itinerary_locations.append({
                        "day": day_num,
                        "name": name,
                        "type": place_type,
                        "lat": lat,
                        "lng": lng
                    })
    
    return itinerary_locations

def process_audio_stream():
    while True:
        try:
            audio_data = audio_queue.get()
            if audio_data is None:
                break
            with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as temp_wav:
                process = subprocess.Popen([
                    'ffmpeg', '-i', 'pipe:0', '-f', 'wav', temp_wav.name,
                    '-y'
                ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                process.communicate(input=audio_data)
                data, samplerate = sf.read(temp_wav.name)
                os.unlink(temp_wav.name)
        except Exception as e:
            print(f"Audio processing error: {str(e)}")

audio_thread = threading.Thread(target=process_audio_stream, daemon=True)
audio_thread.start()

def generate_groq_response(prompt, memory):
    history = memory.load_memory_variables({})["history"]
    messages = []
    for message in history:
        if isinstance(message, SystemMessage):
            messages.append({"role": "system", "content": message.content})
        elif isinstance(message, HumanMessage):
            messages.append({"role": "user", "content": message.content})
        elif isinstance(message, AIMessage):
            messages.append({"role": "assistant", "content": message.content})
    messages.append({"role": "user", "content": prompt})
    chat_completion = groq_client.chat.completions.create(
        messages=messages,
        model="llama3-70b-8192",
        temperature=0.5,
        max_tokens=4000,
        stream=False
    )
    memory.save_context({"input": prompt}, {"output": chat_completion.choices[0].message.content})
    return chat_completion.choices[0].message.content

def text_to_speech(text):
    try:
        lang = detect(text) if detect(text) != "un" else "en"
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_audio:
            tts = gTTS(text=text[:500], lang=lang)
            tts.save(temp_audio.name)
            with open(temp_audio.name, 'rb') as f:
                audio_data = f.read()
            os.unlink(temp_audio.name)
            return audio_data
    except Exception as e:
        print(f"TTS error: {str(e)}")
        return None

def generate_pdf(itinerary, destination, trip_details):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    elements = [
        Paragraph(f"{destination.upper()} TRAVEL ITINERARY", getSampleStyleSheet()['Title']),
        Spacer(1, 12),
        Paragraph(itinerary, getSampleStyleSheet()['Normal'])
    ]
    doc.build(elements)
    buffer.seek(0)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temp_file:
        temp_file.write(buffer.getvalue())
        return temp_file.name

@app.route('/api/itinerary', methods=['POST'])
def create_itinerary():
    try:
        data = request.get_json()
        
        destination = data.get('destination')
        origin = data.get('origin')
        departure_date = data.get('departure_date')
        trip_length = int(data.get('trip_length', 3))
        budget = data.get('budget', 'MEDIUM')
        travelers = int(data.get('travelers', 1))
        interests = data.get('interests', '')
        special_requests = data.get('special_requests', '')

        if not all([destination, origin, departure_date]):
            return jsonify({'error': 'Missing required fields'}), 400

        departure_dt = datetime.strptime(departure_date, '%Y-%m-%d')
        return_date = (departure_dt + timedelta(days=trip_length)).strftime('%Y-%m-%d')

        conversation_state["trip_details"] = {
            "destination": destination,
            "origin": origin,
            "departure_date": departure_date,
            "return_date": return_date,
            "duration": trip_length,
            "budget": budget,
            "travelers": travelers,
            "interests": interests,
            "special_requests": special_requests
        }

        city_code = destination[:3].upper()
        hotels = get_hotels(city_code, budget)
        flights = get_flights(origin, city_code, departure_date, return_date, budget)
        attractions = get_attractions(destination)

        hotels_text = "\n".join([f"- {h['name']} (Rating: {h['rating']})" for h in hotels])
        flights_text = "\n".join([f"- {f['carrier']} at {f['departure']} ({f['price']} {f['currency']})" for f in flights])
        attractions_text = "\n".join([f"- {a['name']} ({a['type']}, Rating: {a['rating']})" for a in attractions])

        prompt = f"""
        Create a detailed {trip_length}-day itinerary for {destination} with:
        - Budget: {budget}
        - Travelers: {travelers}
        - Interests: {interests}
        - Special requests: {special_requests if special_requests else 'None'}
        
        Available Hotels:
        {hotels_text}
        
        Flight Options:
        {flights_text}
        
        Top Attractions:
        {attractions_text}
        
        Provide the itinerary in clear, well-structured format without emojis.
        """

        itinerary = generate_groq_response(prompt, conversation_state["memory"])
        conversation_state["generated_itinerary"] = itinerary
        
        # Generate PDF
        pdf_path = generate_pdf(itinerary, destination, conversation_state["trip_details"])
        conversation_state["pdf_path"] = pdf_path

        # Extract locations with coordinates
        locations = extract_itinerary_locations(itinerary, destination)

        return jsonify({
            'itinerary': itinerary,
            'trip_details': conversation_state["trip_details"],
            'locations': locations
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/itinerary/pdf', methods=['GET'])
def get_itinerary_pdf():
    if not conversation_state["pdf_path"] or not os.path.exists(conversation_state["pdf_path"]):
        return jsonify({'error': 'No PDF available'}), 404
    return send_file(
        conversation_state["pdf_path"],
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"{conversation_state['trip_details']['destination']}_itinerary.pdf"
    )

@app.route('/api/chat', methods=['POST'])
def chat():
    try:
        data = request.get_json()
        user_input = data.get('message')
        
        if not user_input:
            return jsonify({'error': 'No message provided'}), 400

        context = f"""
        Current itinerary details:
        Destination: {conversation_state["trip_details"].get("destination", "N/A")}
        Dates: {conversation_state["trip_details"].get("departure_date", "N/A")} to {conversation_state["trip_details"].get("return_date", "N/A")}
        Budget: {conversation_state["trip_details"].get("budget", "N/A")}
        Interests: {conversation_state["trip_details"].get("interests", "N/A")}
        
        User question: {user_input}
        
        Please provide a helpful response considering the current itinerary.
        """

        response = generate_groq_response(context, conversation_state["memory"])
        
        return jsonify({
            'response': response
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/audio', methods=['POST'])
def process_audio():
    try:
        if 'audio' not in request.files:
            return jsonify({'error': 'No audio file provided'}), 400
            
        audio_file = request.files['audio']
        audio_data = audio_file.read()
        audio_queue.put(audio_data)
        
        text = request.form.get('text', 'Thank you for your audio input')
        audio_response = text_to_speech(text)
        
        if audio_response:
            return Response(
                audio_response,
                mimetype='audio/mp3',
                headers={'Content-Disposition': 'attachment; filename=response.mp3'}
            )
        else:
            return jsonify({'error': 'Failed to generate audio response'}), 500
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/speech', methods=['POST'])
def get_speech():
    try:
        data = request.get_json()
        text = data.get('text')
        
        if not text:
            return jsonify({'error': 'No text provided'}), 400
            
        audio_data = text_to_speech(text)
        if audio_data:
            return Response(
                audio_data,
                mimetype='audio/mp3',
                headers={'Content-Disposition': 'attachment; filename=speech.mp3'}
            )
        else:
            return jsonify({'error': 'Failed to generate speech'}), 500
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
