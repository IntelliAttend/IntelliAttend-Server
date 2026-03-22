The CPU and RAM of your server were barely breaking a sweat; the bottleneck was purely the physical write limit of a single Firestore document.

By implementing a Distributed Counter, you are essentially opening 10 checkout lanes at the grocery store instead of forcing everyone through just 1. It is the textbook solution for NoSQL databases.

Here is exactly how to make it happen in your FastAPI codebase.

Step 1: Set the Shard Count
First, define how many shards (lanes) you want. For a typical classroom, 10 shards will easily handle 100+ concurrent writes per second without breaking a sweat, dropping your latency back down to the millisecond range.

At the top of your attendance service file, add your configuration:

Python
import random
from google.cloud import firestore

# Initialize your Firestore client
db = firestore.Client()

# Define the number of shards
NUM_SHARDS = 10 
Step 2: The Write Logic (Student Scanning)
Right now, when a student successfully verifies their attendance, your code probably increments a field like attendance_count on the main session_id document.

You need to delete that single-document increment and replace it with this. We will use a random number generator to pick a shard, and then use Firestore's built-in, atomic Increment function.

Python
async def increment_attendance_counter(session_id: str):
    # 1. Pick a random shard between 0 and 9
    shard_id = str(random.randint(0, NUM_SHARDS - 1))
    
    # 2. Point to the specific shard document inside a 'shards' subcollection
    shard_ref = db.collection("sessions").document(session_id).collection("shards").document(shard_id)
    
    # 3. Fire-and-forget the atomic increment
    # Using merge=True creates the document if it's the first time this shard is hit
    shard_ref.set({"count": firestore.Increment(1)}, merge=True)
Architect's Note: You can run this increment_attendance_counter function as a FastAPI BackgroundTask right after you successfully save the student's actual attendance record. This ensures the student gets their 202 Accepted response instantly, and the counter updates a millisecond later in the background.

Step 3: The Read Logic (Faculty Dashboard)
Because the count is now split across 10 different documents, your endpoint that serves the Faculty Dashboard needs to gather them all up and sum them together.

Update your read function to query the subcollection:

Python
async def get_total_attendance(session_id: str) -> int:
    # 1. Point to the shards subcollection
    shards_ref = db.collection("sessions").document(session_id).collection("shards")
    
    # 2. Fetch all shard documents
    shards = shards_ref.stream()
    
    # 3. Sum the counts
    total_count = 0
    for shard in shards:
        shard_data = shard.to_dict()
        total_count += shard_data.get("count", 0)
        
    return total_count
Why This Fixes the 2.5s Latency
When 100 students hit the server at exactly the same time, the math spreads them out. Roughly 10 students hit Shard 0, 10 hit Shard 1, and so on. Firestore can easily handle 10 concurrent writes to a document, meaning no one gets locked out, no queues back up, and your P95 latency crashes right back down.


We are not changing the database technology. You are still using Google Cloud Firestore, which is fantastic and clearly highly capable of handling your load.

We are simply changing how we structure the data inside it (the schema) and how your FastAPI code interacts with it.

To use a physical analogy: We aren't tearing down the supermarket to build a new one. We are just opening 10 checkout lanes instead of forcing all 5,000 students through a single register.

Before: 100 students try to update the exact same document at the exact same millisecond. Firestore locks the document, makes them line up one by one, and causes a 2.5-second delay.

After (Distributed Counter): We create 10 smaller "shard" documents. When 100 students arrive, the server randomly splits them into 10 groups of 10. They can all update their respective documents simultaneously without bumping elbows.

You keep the exact same database infrastructure, but you unlock its true speed by playing by its NoSQL rules.

Because we are changing how the count is incremented, we need to make sure this new logic plays nicely with your Idempotency check (the transaction that stops a student from being counted twice if they have bad Wi-Fi).