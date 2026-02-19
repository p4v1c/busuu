import argparse
import base64
from curl_cffi import requests
import time
import random
import uuid
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# ================= CONFIGURATION GLOBALE =================
BASE_URL = "https://api.busuu.com"
HEADERS = {}
print_lock = threading.Lock()

def safe_print(*args, **kwargs):
    """ Permet d'éviter que les textes se chevauchent dans le terminal à cause du multithreading """
    with print_lock:
        print(*args, **kwargs)

def setup_headers(raw_input):
    """ Configure les headers avec le token extrait """
    global HEADERS
    
    # Extraction intelligente
    if "access-token=" in raw_input:
        try:
            clean_token = raw_input.split("access-token=")[1].split(";")[0]
        except IndexError:
            clean_token = raw_input.strip()
    else:
        clean_token = raw_input.strip()

    HEADERS = {
        "Authorization": f"Bearer {clean_token}",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
        "X-Pwnfox-Color": "blue",
        "Origin": "https://www.busuu.com",
        "Referer": "https://www.busuu.com/",
        "Accept": "application/json, text/plain, */*"
    }

# ================= UTILS =================

def generate_uuid(): 
    return str(uuid.uuid4())

def generate_hex_uuid(): 
    return uuid.uuid4().hex

def safe_request(method, url, json_data=None):
    try:
        if method == "GET":
            response = requests.get(url, headers=HEADERS, impersonate="chrome110")
        else:
            response = requests.post(url, json=json_data, headers=HEADERS, impersonate="chrome110")
        
        if response.status_code in [200, 201]:
            return response.json(), 200, None
        
        if response.status_code == 204:
            return {"success": True}, 204, None
            
        return None, response.status_code, response.text

    except Exception as e:
        return None, 0, str(e)

def resolve_title(key, translation_map, lang='fr'):
    if key in translation_map:
        return translation_map[key].get(lang, {}).get('value') or translation_map[key].get('en', {}).get('value')
    return key

# ================= API CALLS =================

def get_user_details():
    safe_print("[*] Récupération du Profil Utilisateur...")
    data, status, text = safe_request("GET", f"{BASE_URL}/users/me")
    
    if data and status == 200:
        u = data['data']
        course_id = u.get('current_course_pack')
        return {
            "uid": u['uid'], 
            "user_uuid": u['uuid'], 
            "course_id": course_id,
            "lang_learn": u.get('languages', {}).get('learning_default', 'en'),
            "lang_int": u.get('languages', {}).get('interface', 'fr'),
            "institution_id": u.get('institution', {}).get('institution_id') 
        }
    else:
        safe_print(f"[-] Erreur {status} : Impossible d'authentifier la session.")
        safe_print("[-] Vérifie que ton token passé dans --cookie est correct et non expiré.")
        return None

def get_all_course_packs(lang_learn, lang_int):
    safe_print(f"[*] Récupération du catalogue complet des cours pour la langue '{lang_learn}'...")
    url = f"{BASE_URL}/api/courses-overview?translations=en,fr&interface_language={lang_int}&lang1={lang_learn}&content_version=3.0"
    
    data, status, _ = safe_request("GET", url)
    course_ids = []
    
    if data and status == 200:
        overviews = data.get('data', {}).get('overviews', [])
        for overview in overviews:
            if overview.get('language') == lang_learn:
                for pack in overview.get('structure', []):
                    course_ids.append(pack['id'])
                    
    safe_print(f"[+] {len(course_ids)} Course Packs trouvés dans le catalogue.")
    return course_ids

def get_course_structure(course_id, lang_int, lang_learn):
    url = f"{BASE_URL}/api/course-pack/{course_id}?translations=en,fr&interface_language={lang_int}&lang1={lang_learn}&content_version=3.0"
    
    data, status, _ = safe_request("GET", url)
    courses = []
    checkpoints = []
    
    if data and status == 200:
        translations = data['data'].get('translation_map', {})
        levels = data['data']['course_pack']['structure']
        
        for level in levels:
            pack_level_id = level['id']
            for objective in level.get('structure', []):
                
                obj_type = objective.get('type', 'objective')
                obj_id = objective.get('id')
                
                title_key = objective.get('content', {}).get('title')
                clean_title = resolve_title(title_key, translations, lang_int)
                
                item_data = {
                    "objective_id": obj_id,
                    "title": clean_title,
                    "pack_level_id": pack_level_id,
                    "activities": []
                }
                
                for unit in objective.get('structure', []):
                    for act in unit.get('structure', []):
                        item_data['activities'].append(act['id'])
                
                if obj_type == "checkpoint":
                    checkpoints.append(item_data)
                else:
                    courses.append(item_data)
                        
    return courses, checkpoints


def confirm_ui_sync(user_infos, objective_id):
    safe_request("GET", f"{BASE_URL}/api/scores/objectives/{objective_id}")
    safe_request("GET", f"{BASE_URL}/progress/users/{user_infos['uid']}/completed-lessons")


# ================= SOLVERS (MOTEURS DE RÉSOLUTION) =================

def solve_normal_course_activity(user_infos, activity_id, current_course_id):
    data, _, _ = safe_request("GET", f"{BASE_URL}/api/v2/component/{activity_id}")
    if not data: return 0

    exercises = []
    def find_exercises(obj):
        if isinstance(obj, dict):
            if obj.get('class') == 'exercise': 
                exercises.append(obj)
            for key in obj: 
                find_exercises(obj[key])
        elif isinstance(obj, list):
            for item in obj: 
                find_exercises(item)
    find_exercises(data)

    if not exercises: return 0
    
    activity_session_id = generate_uuid()

    for i, ex in enumerate(exercises):
        ex_type = ex.get('type', 'mixed')
        
        payload_v1 = {
            "events": [{
                "verb": "graded", "platform": "web", "uid": str(user_infos['uid']),
                "language": user_infos['lang_learn'], "interface_language": user_infos['lang_int'],
                "client_version": "40.43.0", "session_id": activity_session_id,
                "activity_id": activity_id, "exercise_id": ex['id'],
                "ts": int(time.time() * 1000), "score": 1,
                "exercise_type": ex_type, "graded": True,
                "grammar": False, "vocab": False, "session_order": i + 1,
                "params": {"source": "course", "activity_type": "mixed", "skipped": False}
            }],
            "uid": user_infos['uid']
        }
        safe_request("POST", f"{BASE_URL}/progress", payload_v1)
        
        payload_v3 = {
            "events": [{
                "transaction_id": generate_hex_uuid(),
                "user_id": user_infos['user_uuid'],
                "start_time": int(time.time()) - 5, "end_time": int(time.time()), "timestamp": int(time.time()),
                "platform": "web", "client_version": "40.43.0",
                "learning_item_type": "exercise", "learning_item_id": ex['id'],
                "learning_item_details": {
                    "interface_language": user_infos['lang_int'], "course_language": user_infos['lang_learn'],
                    "exercise_type": ex_type, "gradable": True,
                    "institution_id": user_infos['institution_id'], "passed": True,
                    "activity_id": activity_id, "objective_id": "ignored",
                    "learning_scope_type": "course", "learning_scope_id": current_course_id
                }
            }]
        }
        safe_request("POST", f"{BASE_URL}/v3/progress", payload_v3)
        time.sleep(0.05) # Micro-pause API
        
    return len(exercises)

def validate_normal_course(user_infos, objective_id):
    payload = {
        "events": [{
            "id": objective_id, "class": "objective", "type": "objective", 
            "passed": True, "verb": "finished", "end_time": int(time.time() * 1000),
            "language": user_infos['lang_learn'], "interface_language": user_infos['lang_int']
        }],
        "uid": user_infos['uid']
    }
    safe_request("POST", f"{BASE_URL}/progress", payload)
    confirm_ui_sync(user_infos, objective_id)


def solve_checkpoint_activity(user_infos, objective_id, pack_level_id, current_course_id):
    url_component = f"{BASE_URL}/api/v2/component/{objective_id}?platform=web&lang1={user_infos['lang_learn']}&interface_language={user_infos['lang_int']}&translations=en,fr&content_version=3.0"
    data, status, _ = safe_request("GET", url_component)
    if not data: return 0

    items_to_solve = []
    try:
        activity_block = data.get('structure', [])[0].get('structure', [])[0]
        activity_id = activity_block.get('id')
        items_to_solve = activity_block.get('structure', [])
    except Exception:
        return 0

    if not items_to_solve: return 0
    
    activity_session_id = generate_uuid()

    for i, ex in enumerate(items_to_solve):
        ex_type = ex.get('type', 'mixed')
        
        payload_v1 = {
            "events": [{
                "verb": "viewed", "platform": "web", "uid": str(user_infos['uid']),
                "language": user_infos['lang_learn'], "interface_language": user_infos['lang_int'],
                "client_version": "40.43.0", "session_id": activity_session_id,
                "activity_id": activity_id, "exercise_id": ex['id'],
                "ts": int(time.time() * 1000), "score": 1,
                "exercise_type": ex_type, "graded": True,
                "grammar": False, "vocab": False, "session_order": i + 1,
                "params": {"source": "checkpoint", "activity_type": "mixed", "skipped": False}
            }],
            "uid": user_infos['uid']
        }
        safe_request("POST", f"{BASE_URL}/progress", payload_v1)
        
        start_time = int(time.time()) - random.randint(30, 90) 
        end_time = int(time.time())
        
        payload_v3 = {
            "events": [{
                "transaction_id": generate_hex_uuid(),
                "user_id": user_infos['user_uuid'],
                "start_time": start_time, "end_time": end_time, "timestamp": end_time,
                "platform": "web", "client_version": "40.43.0",
                "learning_item_type": "exercise", "learning_item_id": ex['id'],
                "learning_item_details": {
                    "interface_language": user_infos['lang_int'], "course_language": user_infos['lang_learn'],
                    "exercise_type": ex_type, "gradable": True,
                    "institution_id": user_infos['institution_id'], "passed": True,
                    "activity_id": activity_id, "objective_id": objective_id,
                    "pack_level_id": pack_level_id,
                    "learning_scope_type": "course", "learning_scope_id": current_course_id
                }
            }]
        }
        safe_request("POST", f"{BASE_URL}/v3/progress", payload_v3)
        time.sleep(0.05)
        
    return len(items_to_solve)

def validate_checkpoint(user_infos, objective_id, total_count):
    payload_count = {
        "objective_id": objective_id, "lang": user_infos['lang_learn'],
        "passed_exercises": total_count, "total_exercises": total_count
    }
    safe_request("POST", f"{BASE_URL}/checkpoints/progress", payload_count)
    
    payload_finish = {
        "events": [{
            "id": objective_id, "class": "objective", "type": "checkpoint",
            "passed": True, "verb": "finished", "end_time": int(time.time() * 1000),
            "language": user_infos['lang_learn'], "interface_language": user_infos['lang_int']
        }],
        "uid": user_infos['uid']
    }
    safe_request("POST", f"{BASE_URL}/progress", payload_finish)
    confirm_ui_sync(user_infos, objective_id)


# ================= WORKERS (MULTITHREADING) =================

def process_normal_course_worker(course, user, target_course_id):
    """ Fonction exécutée par chaque thread pour une leçon normale """
    title = course['title'] or "Leçon sans titre"
    total = 0
    for act_id in course['activities']:
        total += solve_normal_course_activity(user, act_id, target_course_id)
        
    if total > 0:
        validate_normal_course(user, course['objective_id'])
        safe_print(f"   [+] Validé : {title[:40]}... ({total} exos)")
    else:
        safe_print(f"   [-] Ignoré (déjà fait/vide) : {title[:40]}...")

def process_checkpoint_worker(cp, user, target_course_id):
    """ Fonction exécutée par chaque thread pour un checkpoint """
    total_exercises = solve_checkpoint_activity(user, cp['objective_id'], cp['pack_level_id'], target_course_id)
        
    if total_exercises > 0:
        validate_checkpoint(user, cp['objective_id'], total_exercises)
        safe_print(f"   [+] CHECKPOINT Validé : {cp['objective_id']} ({total_exercises} exos)")
    else:
        safe_print(f"   [-] CHECKPOINT Ignoré : {cp['objective_id']}")


def process_single_course_pack(user, target_course_id, max_threads):
    """ Gère le flux complet pour un ID de cours spécifique avec multithreading """
    courses, checkpoints = get_course_structure(target_course_id, user['lang_int'], user['lang_learn'])
    
    safe_print(f"\n[+] {len(courses)} Leçons et {len(checkpoints)} Checkpoints trouvés pour le cours {target_course_id}.")

    # --- PHASE 1 : LEÇONS NORMALES ---
    if courses:
        safe_print("\n" + "-"*50)
        safe_print(f"   PHASE 1 : LEÇONS NORMALES (Threads: {max_threads})")
        safe_print("-" * 50)
        
        with ThreadPoolExecutor(max_workers=max_threads) as executor:
            futures = [executor.submit(process_normal_course_worker, course, user, target_course_id) for course in courses]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    safe_print(f"   [!] Erreur Thread Leçon : {e}")

    # --- PHASE 2 : CHECKPOINTS ---
    if checkpoints:
        safe_print("\n" + "-"*50)
        safe_print(f"   PHASE 2 : CHECKPOINTS (Threads: {max_threads})")
        safe_print("-" * 50)
        
        with ThreadPoolExecutor(max_workers=max_threads) as executor:
            futures = [executor.submit(process_checkpoint_worker, cp, user, target_course_id) for cp in checkpoints]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    safe_print(f"   [!] Erreur Thread Checkpoint : {e}")


# ================= MAIN & CLI =================

def main():
    # Configuration du parseur d'arguments (Menu --help)
    parser = argparse.ArgumentParser(
        description="🚀 Busuu Master Auto-Solver - Complétez automatiquement vos cours Busuu à la vitesse de la lumière.",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
Exemples d'utilisation:
  1. Mode Normal (Cours actuel uniquement, 10 threads par défaut) :
     python3 busuu.py -c "eyJhbGciOi..."
     
  2. Mode Intensif (Valide tous les cours du catalogue, 20 threads) :
     python3 busuu.py -c "eyJhbGciOi..." --intensive -t 20
     
  3. String de cookie entière copiée depuis le navigateur :
     python3 busuu.py -c "AWSALB=xxx; access-token=eyJhb...; _ga=xxx"
        """
    )
    
    parser.add_argument(
        "-c", "--cookie", 
        required=True, 
        help="Ton token JWT (commence par eyJ...) OU ta string de cookies complète."
    )
    parser.add_argument(
        "-i", "--intensive", 
        action="store_true", 
        help="Active le mode intensif (Résout TOUS les cours disponibles pour la langue actuelle)."
    )
    parser.add_argument(
        "-t", "--threads", 
        type=int, 
        default=10, 
        help="Nombre de requêtes parallèles. Défaut: 10. (Ex: -t 20 pour aller 2x plus vite)."
    )
    
    args = parser.parse_args()
    
    # Initialisation
    setup_headers(args.cookie)
    
    safe_print("=============================================")
    safe_print("   BUSUU DESTROYER   ")
    safe_print("=============================================")
    
    user = get_user_details()
    if not user: return

    # Exécution selon le mode choisi
    if args.intensive:
        safe_print(f"\n🔥 MODE INTENSIF ACTIVÉ ({args.threads} Threads) 🔥")
        safe_print(f"Le script va récupérer et compléter TOUS les cours disponibles pour {user['lang_learn']}.")
        time.sleep(2)
        
        all_course_packs = get_all_course_packs(user['lang_learn'], user['lang_int'])
        
        if not all_course_packs:
            safe_print("[-] Aucun cours trouvé pour cette langue.")
            return
            
        for idx, pack_id in enumerate(all_course_packs):
            safe_print("\n\n" + "="*60)
            safe_print(f"🚀 DÉMARRAGE DU COURSE PACK [{idx+1}/{len(all_course_packs)}] : {pack_id}")
            safe_print("="*60)
            
            process_single_course_pack(user, pack_id, args.threads)
            
            # Pause entre les gros modules pour limiter le ban rate
            time.sleep(3)
            
    else:
        safe_print(f"\n🟢 MODE STANDARD ({args.threads} Threads)")
        safe_print(f"Le script va compléter uniquement le cours actuel : {user['course_id']}")
        safe_print("Astuce: Utilise l'argument --intensive pour valider tout le catalogue.")
        time.sleep(1)
        
        process_single_course_pack(user, user['course_id'], args.threads)
        
    safe_print("\n\n[+] MISSION ACCOMPLIE ! 🎉")

if __name__ == "__main__":
    main()
