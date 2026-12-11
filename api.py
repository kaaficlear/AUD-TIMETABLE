from fastapi import FastAPI, Query
import pymongo
from pymongo.server_api import ServerApi
from pydantic import BaseModel
from datetime import datetime
import re
from typing import Optional
app = FastAPI()

# Connect to MongoDB cluster
uri = "mongodb+srv://priyanshmaurya:mummypapaM@timetable.yramfud.mongodb.net/?authSource=admin&retryWrites=true&w=majority"
client = pymongo.MongoClient(uri, server_api=ServerApi('1'))
db = client['timetable_db']

# --- DATA MODELS ---
class UserAuth(BaseModel):
    uid: str
    email: str

class UserProfileUpdate(BaseModel):
    uid: str
    username: str
    dob: str
    gender: str
    university: str
    course: str
    year: str

class PasswordResetVerify(BaseModel):
    email: str
    username: str
    dob: str

class AvatarUpdate(BaseModel):
    uid: str
    profile_pic: str

class PremiumRestoreRequest(BaseModel):
    uid: str

class FriendRequestData(BaseModel):
    from_uid: str
    from_username: str
    to_username: str

class FriendActionData(BaseModel):
    uid: str
    friend_username: str

# NEW: Model for saving subjects
class SavedSubjectsData(BaseModel):
    uid: str
    saved_subjects: list[str]


# --- TIMETABLE ENDPOINTS ---
@app.get("/")
def home():
    return {"message": "Campus Timetable API is LIVE!"}

@app.get("/holidays")
def get_holidays(university: str = Query("Dr. B.R. Ambedkar University Delhi")):
    try:
        records = list(db.holidays.find({"university": university}, {"_id": 0}).sort("raw_date", 1))
        return {"status": "success", "data": records}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.get("/version")
def get_app_version():
    return {
        "status": "success",
        "latest_version": "1.0",
        "download_url": "https://github.com/kaaficlear/AUD-TIMETABLE/releases"
    }

@app.get("/schedule")
def get_full_schedule():
    try:
        pipeline = [
            {"$lookup": {"from": "courses", "localField": "course_code", "foreignField": "course_code", "as": "course_info"}},
            {"$unwind": {"path": "$course_info", "preserveNullAndEmptyArrays": True}},
            {"$addFields": {"course_name": "$course_info.course_name", "semester": "$course_info.semester"}},
            {"$project": {"_id": 0, "course_info": 0}}
        ]
        schedule_data = list(db.schedule.aggregate(pipeline))
        return {"status": "success", "total_classes": len(schedule_data), "data": schedule_data}
    except Exception as e:
        return {"status": "error", "message": str(e)}

def is_time_in_slot(check_time_str: str, start_time_str: str, end_time_str: str) -> bool:
    try:
        fmt = "%I:%M %p"
        check_time = datetime.strptime(check_time_str.strip().upper(), fmt).time()
        start_time = datetime.strptime(start_time_str.strip().upper(), fmt).time()
        end_time = datetime.strptime(end_time_str.strip().upper(), fmt).time()
        return start_time <= check_time < end_time
    except ValueError:
        return False


@app.get("/rooms/empty")
def get_empty_rooms(
    day: str = Query(...),
    time: str = Query(...),
    university: Optional[str] = Query(None),
    campus: Optional[str] = Query(None),
    school: Optional[str] = Query(None)
):
    try:
        # 1. Build optional scope filter (works both before and after multi-campus migration)
        scope_filter = {}
        if university and db.rooms.count_documents({"university": university}) > 0:
            scope_filter["university"] = university
        if campus and db.rooms.count_documents({"campus": campus}) > 0:
            scope_filter["campus"] = campus

        # 2. Gather all rooms dynamically from the updated `rooms` collection
        all_rooms = db.rooms.distinct("room_code", scope_filter)
        if not all_rooms:
            all_rooms = db.schedule.distinct("room_code", scope_filter)
        all_rooms = [str(r).strip() for r in all_rooms if r and str(r).strip()]

        # 3. Find all rooms occupied at `day` + `time` from the updated `schedule` collection
        day_filter = {**scope_filter, "day_of_week": {"$regex": f"^{day.strip()}$", "$options": "i"}}
        todays_classes = list(db.schedule.find(day_filter, {"_id": 0, "room_code": 1, "time_slot": 1}))

        busy_rooms = set()
        for cls in todays_classes:
            ts = cls.get("time_slot")
            room = cls.get("room_code")
            if isinstance(ts, dict) and room:
                start = ts.get("start_time", "")
                end = ts.get("end_time", "")
                if start and end and is_time_in_slot(time, start, end):
                    busy_rooms.add(str(room).strip())

        # 4. Return sorted list of empty rooms
        empty_rooms = sorted([r for r in all_rooms if r not in busy_rooms])

        return {
            "status": "success",
            "day_checked": day,
            "time_checked": time,
            "total_rooms": len(all_rooms),
            "total_empty": len(empty_rooms),
            "data": empty_rooms,
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}

# --- USER & AUTH ENDPOINTS ---
@app.post("/users/sync")
async def sync_user(user: UserAuth):
    existing_user = db.users.find_one({"uid": user.uid})
    if existing_user:
        return {
            "message": "User exists",
            "is_premium": existing_user.get("is_premium", False),
            "profile_completed": existing_user.get("profile_completed", False),
            "university": existing_user.get("university", ""),
            "username": existing_user.get("username", ""),
            "profile_pic": existing_user.get("profile_pic", "")
        }
    
    new_user = {
        "uid": user.uid,
        "email": user.email,
        "is_premium": False,
        "profile_completed": False,
        "university": "",
        "username": "",
        "profile_pic": "",
        "saved_subjects": [] # Default empty subjects
    }
    db.users.insert_one(new_user)
    return {"message": "New user registered", "is_premium": False, "profile_completed": False, "university": "", "username": "", "profile_pic": ""}

@app.get("/users/check-username")
def check_username(username: str = Query(...)):
    clean_username = username.strip().lower()
    if not clean_username:
        return {"available": False, "message": "Username cannot be empty"}
        
    existing_user = db.users.find_one({"username": {"$regex": f"^{clean_username}$", "$options": "i"}})
    return {"available": existing_user is None}

@app.post("/users/update-profile")
def update_profile(profile: UserProfileUpdate):
    clean_username = profile.username.strip()
    existing = db.users.find_one({"username": {"$regex": f"^{clean_username}$", "$options": "i"}, "uid": {"$ne": profile.uid}})
    if existing:
        return {"status": "error", "message": "Username already taken by another account"}

    db.users.update_one(
        {"uid": profile.uid},
        {"$set": {
            "username": clean_username,
            "dob": profile.dob,
            "gender": profile.gender,
            "university": profile.university,
            "course": profile.course,
            "year": profile.year,
            "profile_completed": True
        }}
    )
    return {"status": "success"}

@app.post("/users/update-avatar")
def update_avatar(data: AvatarUpdate):
    db.users.update_one({"uid": data.uid}, {"$set": {"profile_pic": data.profile_pic}})
    return {"status": "success"}

# NEW: Saves the user's bookmarked subjects to MongoDB
@app.post("/users/save-subjects")
def save_subjects(data: SavedSubjectsData):
    db.users.update_one({"uid": data.uid}, {"$set": {"saved_subjects": data.saved_subjects}})
    return {"status": "success"}

@app.post("/users/verify-reset")
def verify_reset(data: PasswordResetVerify):
    user = db.users.find_one({"email": data.email})
    if not user:
        return {"status": "error", "message": "Email not found in database."}

    db_username = user.get("username", "").lower()
    db_dob = user.get("dob", "")

    if db_username == data.username.lower() and db_dob == data.dob:
        return {"status": "success"}
    else:
        return {"status": "error", "message": "Security details do not match."}

# --- PREMIUM ENDPOINTS ---
@app.post("/premium/restore")
def restore_premium(data: PremiumRestoreRequest):
    user = db.users.find_one({"uid": data.uid})
    if user and user.get("is_premium", False):
        return {"status": "success", "is_premium": True, "plan": user.get("premium_plan", "Semester Pass")}
    return {"status": "not_found", "is_premium": False}

# --- FASTAPI FRIENDS ENDPOINTS ---
def _safe_avatar(pic, username: str) -> str:
    if pic and isinstance(pic, str) and pic.startswith(("http://", "https://")):
        return pic
    return f"https://api.dicebear.com/7.x/avataaars/png?seed={username}"


@app.post("/friends/request")
def send_request(data: FriendRequestData):
    try:
        clean_target = data.to_username.strip().lstrip("@")
        clean_from = data.from_username.strip().lstrip("@")

        if not clean_target:
            return {"status": "error", "message": "Please enter a valid username."}

        target_user = db.users.find_one(
            {"username": {"$regex": f"^{re.escape(clean_target)}$", "$options": "i"}}
        )
        if not target_user:
            return {"status": "error", "message": "User not found"}

        target_uid = target_user.get("uid")
        target_username = target_user.get("username", clean_target)

        if target_uid == data.from_uid or target_username.lower() == clean_from.lower():
            return {"status": "error", "message": "You cannot send a request to yourself."}

        # Check if already friends
        already_friends = db.friends.find_one({
            "user1": {"$regex": f"^{re.escape(clean_from)}$", "$options": "i"},
            "user2": {"$regex": f"^{re.escape(target_username)}$", "$options": "i"},
        })
        if already_friends:
            return {"status": "error", "message": "You are already friends with this user."}

        # Prevent duplicate pending requests
        existing_req = db.pending_requests.find_one({
            "$or": [
                {"target_uid": target_uid},
                {"target_username": {"$regex": f"^{re.escape(target_username)}$", "$options": "i"}},
            ],
            "username": {"$regex": f"^{re.escape(clean_from)}$", "$options": "i"},
        })
        if existing_req:
            return {"status": "error", "message": "Request already sent and waiting for approval."}

        sender_user = db.users.find_one({"uid": data.from_uid})
        sender_avatar = _safe_avatar(
            sender_user.get("profile_pic") if sender_user else None,
            clean_from,
        )

        db.pending_requests.insert_one({
            "target_uid": target_uid,
            "target_username": target_username,
            "from_uid": data.from_uid,
            "username": clean_from,
            "avatar": sender_avatar,
            "created_at": datetime.utcnow().isoformat(),
        })
        return {"status": "success", "message": f"Request sent to @{target_username}"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@app.post("/friends/accept")
def accept_request(data: FriendActionData):
    try:
        my_user = db.users.find_one({"uid": data.uid})
        if not my_user:
            return {"status": "error", "message": "User not found"}

        my_username = (my_user.get("username") or "").strip()
        friend_clean = data.friend_username.strip().lstrip("@")

        friend_doc = db.users.find_one(
            {"username": {"$regex": f"^{re.escape(friend_clean)}$", "$options": "i"}}
        )
        canonical_friend = friend_doc.get("username", friend_clean) if friend_doc else friend_clean

        # Clear matching pending requests (by uid or username)
        target_match = [{"target_uid": data.uid}]
        if my_username:
            target_match.append(
                {"target_username": {"$regex": f"^{re.escape(my_username)}$", "$options": "i"}}
            )

        db.pending_requests.delete_many({
            "$or": target_match,
            "username": {"$regex": f"^{re.escape(friend_clean)}$", "$options": "i"},
        })

        # Upsert both directions so duplicates are never created
        if my_username:
            db.friends.update_one(
                {"user1": my_username, "user2": canonical_friend},
                {"$set": {"user1": my_username, "user2": canonical_friend}},
                upsert=True,
            )
            db.friends.update_one(
                {"user1": canonical_friend, "user2": my_username},
                {"$set": {"user1": canonical_friend, "user2": my_username}},
                upsert=True,
            )

        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@app.post("/friends/decline")
def decline_request(data: FriendActionData):
    try:
        my_user = db.users.find_one({"uid": data.uid})
        my_username = (my_user.get("username") or "").strip() if my_user else ""
        friend_clean = data.friend_username.strip().lstrip("@")

        target_match = [{"target_uid": data.uid}]
        if my_username:
            target_match.append(
                {"target_username": {"$regex": f"^{re.escape(my_username)}$", "$options": "i"}}
            )

        db.pending_requests.delete_many({
            "$or": target_match,
            "username": {"$regex": f"^{re.escape(friend_clean)}$", "$options": "i"},
        })
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@app.get("/friends/list")
def get_friends_list(uid: str = Query(...)):
    try:
        user = db.users.find_one({"uid": uid})
        if not user:
            return {"status": "error", "message": "User not found"}

        my_username = (user.get("username") or "").strip()

        # Match received requests by either target_uid OR target_username
        pending_query = [{"target_uid": uid}]
        if my_username:
            pending_query.append(
                {"target_username": {"$regex": f"^{re.escape(my_username)}$", "$options": "i"}}
            )

        raw_pending = list(db.pending_requests.find({"$or": pending_query}, {"_id": 0}))

        # Deduplicate & ensure valid HTTP avatar URLs
        seen_senders = set()
        pending = []
        for req in raw_pending:
            sender_name = (req.get("username") or "").strip()
            if not sender_name or sender_name.lower() in seen_senders:
                continue
            seen_senders.add(sender_name.lower())
            req["username"] = sender_name
            req["avatar"] = _safe_avatar(req.get("avatar"), sender_name)
            pending.append(req)

        # Fetch friends (case-insensitive)
        friends_cursor = (
            db.friends.find(
                {"user1": {"$regex": f"^{re.escape(my_username)}$", "$options": "i"}},
                {"_id": 0},
            )
            if my_username
            else []
        )

        rich_friends = []
        seen_friends = set()
        current_day = datetime.now().strftime("%A")

        for f in friends_cursor:
            friend_name = (f.get("user2") or "").strip()
            if not friend_name or friend_name.lower() in seen_friends:
                continue
            seen_friends.add(friend_name.lower())

            friend_profile = db.users.find_one(
                {"username": {"$regex": f"^{re.escape(friend_name)}$", "$options": "i"}}
            )
            if not friend_profile:
                continue

            canonical_name = friend_profile.get("username", friend_name)
            avatar = _safe_avatar(friend_profile.get("profile_pic"), canonical_name)

            saved_subjects = friend_profile.get("saved_subjects")
            if not isinstance(saved_subjects, list):
                saved_subjects = []

            friend_schedule = []
            if saved_subjects:
                friend_schedule_cursor = db.schedule.aggregate([
                    {
                        "$match": {
                            "course_code": {"$in": saved_subjects},
                            "day_of_week": current_day,
                        }
                    },
                    {
                        "$lookup": {
                            "from": "courses",
                            "localField": "course_code",
                            "foreignField": "course_code",
                            "as": "course_info",
                        }
                    },
                    {"$unwind": {"path": "$course_info", "preserveNullAndEmptyArrays": True}},
                    {"$addFields": {"course_name": "$course_info.course_name"}},
                ])

                for cls in friend_schedule_cursor:
                    time_str = "TBA"
                    if isinstance(cls.get("time_slot"), dict):
                        time_str = f"{cls['time_slot'].get('start_time', '')} - {cls['time_slot'].get('end_time', '')}"
                    elif isinstance(cls.get("time_slot"), str):
                        time_str = cls.get("time_slot")

                    friend_schedule.append({
                        "course_code": cls.get("course_code", ""),
                        "course_name": cls.get("course_name") or cls.get("course_code", ""),
                        "time_slot": time_str,
                        "room_code": cls.get("room_code", "TBA"),
                    })

            is_free = len(friend_schedule) == 0
            rich_friends.append({
                "username": canonical_name,
                "avatar": avatar,
                "status": "Currently: Free" if is_free else "Has classes today",
                "is_free": is_free,
                "schedule": friend_schedule,
            })

        return {
            "status": "success",
            "friends": rich_friends,
            "pending": pending,
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}