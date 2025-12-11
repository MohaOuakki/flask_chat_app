from flask import Flask, render_template, session, redirect, request, url_for
from flask_socketio import join_room, leave_room, SocketIO
import random
from string import ascii_uppercase
from datetime import datetime

app = Flask(__name__)
app.config['SECRET_KEY'] = 'replace-with-a-secure-random-key'
socketio = SocketIO(app, manage_session=True, cors_allowed_origins="*")

rooms = {}
typing_users = {}  # Track users who are typing

def generate_unique_code(length=4):
    while True:
        code = "".join(random.choice(ascii_uppercase) for _ in range(length))
        if code not in rooms:
            break
    return code

def get_room_info():
    """Helper function to get room information for debugging"""
    return {
        "total_rooms": len(rooms),
        "room_codes": list(rooms.keys()),
        "room_details": {code: {"members": rooms[code]["members"], "message_count": len(rooms[code]["messages"])} for code in rooms}
    }

@app.route('/', methods=["POST", "GET"])
def home():
    session.clear()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()  # Normalize to uppercase
        join = request.form.get("join")
        create = request.form.get("create")

        print(f"DEBUG: name={name}, code={code}, join={join}, create={create}")
        print(f"DEBUG: Available rooms: {list(rooms.keys())}")

        if not name:
            return render_template('home.html', error="Please Enter a Name.", code=code, name=name)
        
        # Handle room creation or joining
        if create:
            # Create a new room (ignore any code entered)
            room = generate_unique_code(4)
            rooms[room] = {"members": 0, "messages": [], "created_at": datetime.now().isoformat()}
            print(f"DEBUG: Created new room: {room}")
            print(f"DEBUG: Room info: {get_room_info()}")
        elif join:
            # Join existing room - code is required
            if not code:
                return render_template('home.html', error="Please Enter a Room Code to join.", code=code, name=name)
            # Normalize code to uppercase for consistency
            code = code.upper().strip()
            # Validate room exists
            print(f"DEBUG: Attempting to join room '{code}'")
            print(f"DEBUG: Available rooms: {list(rooms.keys())}")
            print(f"DEBUG: Room info: {get_room_info()}")
            
            if code not in rooms:
                print(f"DEBUG: Room '{code}' not found. Available rooms: {list(rooms.keys())}")
                return render_template('home.html', error=f"Room '{code}' does not exist. Available rooms: {', '.join(list(rooms.keys())[:5]) if rooms else 'None'}. Please check the code and try again.", code=code, name=name)
            room = code
            print(f"DEBUG: Successfully joining existing room: {room}")
        else:
            # Neither create nor join was pressed (shouldn't happen, but handle gracefully)
            return render_template('home.html', error="Please click either 'Create Room' or 'Join Room'.", code=code, name=name)

        session["room"] = room
        session["name"] = name
        return redirect(url_for("room"))

    return render_template('home.html')

@app.route("/api/rooms", methods=["GET"])
def api_rooms():
    """Debug endpoint to check available rooms"""
    return {
        "rooms": get_room_info(),
        "total_rooms": len(rooms)
    }

@app.route("/room", methods=["GET"])
def room():
    room = session.get("room")
    name = session.get("name")
    
    print(f"DEBUG: Room route - room: {room}, name: {name}")
    print(f"DEBUG: Available rooms: {list(rooms.keys())}")
    
    if room is None or name is None:
        print("DEBUG: Missing room or name in session, redirecting to home")
        return redirect(url_for("home"))
    
    if room not in rooms:
        print(f"DEBUG: Room '{room}' not found in rooms dict. Available: {list(rooms.keys())}")
        # Recreate room if it was deleted (shouldn't happen, but safety net)
        rooms[room] = {"members": 0, "messages": [], "created_at": datetime.now().isoformat()}
        print(f"DEBUG: Recreated room '{room}'")

    # pass username so template can decide which messages are "me"
    return render_template("room.html", code=room, messages=rooms[room]["messages"], username=name)

# Client emits 'send_message' -> server will broadcast 'receive_message'
@socketio.on("send_message")
def handle_send_message(data):
    room = session.get("room")
    name = session.get("name")
    if not room or room not in rooms or not name:
        return

    text = data.get("text", "").strip()
    if not text:
        return

    content = {"name": name, "text": text}

    # store message
    rooms[room]["messages"].append(content)

    # broadcast to room as an explicit event (safer than default 'message')
    socketio.emit("receive_message", content, to=room)

    print(f"{name} said: {text}")

@socketio.on("connect")
def handle_connect(auth):
    room = session.get("room")
    name = session.get("name")
    
    print(f"DEBUG: Socket connect - room: {room}, name: {name}")
    print(f"DEBUG: Available rooms: {list(rooms.keys())}")
    
    if not room or not name:
        # not in a room/session — do nothing
        print("DEBUG: No room or name in session for socket connection")
        return

    # Create room if it doesn't exist (shouldn't happen, but safety net)
    if room not in rooms:
        print(f"DEBUG: Room '{room}' not found, creating it")
        rooms[room] = {"members": 0, "messages": [], "created_at": datetime.now().isoformat()}

    join_room(room)
    rooms[room]["members"] += 1
    
    print(f"DEBUG: {name} joined room {room}. Total members: {rooms[room]['members']}")
    
    socketio.emit("receive_message", {"name": "SYSTEM", "text": f"{name} has entered the room"}, to=room)
    print(f"{name} joined room {room}")

@socketio.on("disconnect")
def handle_disconnect():
    room = session.get("room")
    name = session.get("name")

    if not room or not name:
        return

    leave_room(room)
    
    # Remove from typing users
    if room in typing_users and name in typing_users[room]:
        typing_users[room].remove(name)
        if not typing_users[room]:
            del typing_users[room]
        socketio.emit("typing_status", {"typing_users": typing_users.get(room, [])}, to=room)

    socketio.emit("receive_message", {"name": "SYSTEM", "text": f"{name} has left the room"}, to=room)

    if room in rooms:
        rooms[room]["members"] -= 1
        # Only delete room if no members AND no messages (keep rooms with history)
        # Or if members is negative (shouldn't happen, but safety check)
        if rooms[room]["members"] < 0:
            rooms[room]["members"] = 0
        
        # Don't delete rooms immediately - keep them for at least 5 minutes after last member leaves
        # This allows users to rejoin and see message history
        # Rooms will be cleaned up on server restart anyway
        
        if room in typing_users:
            if not typing_users[room]:
                del typing_users[room]

    print(f"{name} has left the room {room}. Members remaining: {rooms.get(room, {}).get('members', 0)}")

@socketio.on("typing")
def handle_typing(data):
    room = session.get("room")
    name = session.get("name")
    is_typing = data.get("typing", False)
    
    if not room or not name or room not in rooms:
        return
    
    if room not in typing_users:
        typing_users[room] = []
    
    if is_typing:
        if name not in typing_users[room]:
            typing_users[room].append(name)
    else:
        if name in typing_users[room]:
            typing_users[room].remove(name)
    
    # Send updated typing status to all users in room (except sender)
    socketio.emit("typing_status", {"typing_users": [u for u in typing_users[room] if u != name]}, to=room)

@socketio.on("voice")
def handle_voice(data):
    room = session.get("room")
    name = session.get("name")
    
    if not room or room not in rooms or not name:
        return
    
    audio = data.get("audio", "")
    if not audio:
        return

    content = {
        "name": name,
        "audio": audio
    }

    rooms[room]["messages"].append(content)


    socketio.emit("voice", content, to=room)

    print(f"{name} sent a voice message in room {room}")



if __name__ == "__main__":
    socketio.run(app, debug=True)
