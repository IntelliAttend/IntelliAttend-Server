"""
Database Migration Script - Hierarchical Spatial Model
Upgrades existing flat classroom data to Campus → Building → Floor → Room hierarchy

SAFE EXECUTION:
1. Dry-run mode (--dry-run): Preview changes without writing to database
2. Backup mode: Automatically creates JSON backups before migration
3. Rollback capability: Can restore from backup if needed

Usage:
    python scripts/migrate_to_hierarchical_model.py --dry-run  # Preview only
    python scripts/migrate_to_hierarchical_model.py --execute  # Execute migration
    python scripts/migrate_to_hierarchical_model.py --rollback # Restore from backup
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

# Add backend to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import firebase_admin
from firebase_admin import firestore

from app.core.firebase import initialize_firebase
from app.schemas.campus_schema import (
    BoundaryPolygon,
    BuildingCreate,
    CampusCreate,
    Coordinate,
    FloorCreate,
)
from app.services.building_service import BuildingService
from app.services.campus_service import CampusService
from app.services.floor_service import FloorService

# Initialize Firebase
if not firebase_admin._apps:
    initialize_firebase()

db = firestore.client()

# ============================================================================
# CONFIGURATION
# ============================================================================

BACKUP_DIR = Path("./backups")
BACKUP_DIR.mkdir(exist_ok=True)

# MRCET Campus Configuration (from seed_mrcet_data.py)
MRCET_CAMPUS_CONFIG = {
    "campus_id": "mrcet_main",
    "name": "Malla Reddy College of Engineering and Technology",
    "address": "Maisammaguda, Dhulapally (Post via Hakimpet), near Dhulapally Medchal",
    "city": "Secunderabad/Hyderabad",
    "state": "Telangana",
    "country": "India",
    "pin_code": "500014",
    "campus_size_acres": 30,
    "timezone": "Asia/Kolkata",
    # Campus boundary polygon (approximate - should be surveyed for accuracy)
    "center_lat": 17.5563,
    "center_lng": 78.5616,
    "boundary_polygon": [
        {"latitude": 17.5575, "longitude": 78.5600},
        {"latitude": 17.5575, "longitude": 78.5632},
        {"latitude": 17.5551, "longitude": 78.5632},
        {"latitude": 17.5551, "longitude": 78.5600},
        # Polygon auto-closes in schema validator
    ],
    "radius_meters": 800,
}

# CI Block Configuration
CI_BLOCK_CONFIG = {
    "building_id": "building_ci_block",
    "building_code": "CI",
    "name": "CI Block",
    "campus_id": "mrcet_main",
    "center_lat": 17.5563,  # Same as campus for now
    "center_lng": 78.5616,
    "radius_meters": 100,
}

# Floor Configuration
FLOORS = [
    {
        "floor_id": "floor_ci_ground",
        "building_id": "building_ci_block",
        "floor_number": 0,
        "name": "Ground Floor",
    },
    {
        "floor_id": "floor_ci_first",
        "building_id": "building_ci_block",
        "floor_number": 1,
        "name": "First Floor",
    },
]


# ============================================================================
# BACKUP FUNCTIONS
# ============================================================================


def backup_collection(collection_name: str) -> str:
    """Backup a Firestore collection to JSON"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = BACKUP_DIR / f"{collection_name}_backup_{timestamp}.json"

    docs = db.collection(collection_name).stream()
    backup_data = {}
    for doc in docs:
        backup_data[doc.id] = doc.to_dict()

    with open(backup_file, "w") as f:
        json.dump(backup_data, f, indent=2, default=str)

    print(f"✅ Backed up {len(backup_data)} documents from '{collection_name}' to {backup_file}")
    return str(backup_file)


def restore_collection(backup_file: str, collection_name: str):
    """Restore a collection from backup"""
    with open(backup_file) as f:
        backup_data = json.load(f)

    batch = db.batch()
    count = 0
    for doc_id, doc_data in backup_data.items():
        doc_ref = db.collection(collection_name).document(doc_id)
        batch.set(doc_ref, doc_data)
        count += 1

        if count % 500 == 0:  # Firestore batch limit
            batch.commit()
            batch = db.batch()

    if count % 500 != 0:
        batch.commit()

    print(f"✅ Restored {count} documents to '{collection_name}' from {backup_file}")


# ============================================================================
# MIGRATION FUNCTIONS
# ============================================================================


async def create_campus(dry_run: bool = True):
    """Create MRCET campus entity"""
    print("\n📍 Creating Campus Entity...")

    campus = CampusCreate(
        campus_id=MRCET_CAMPUS_CONFIG["campus_id"],
        name=MRCET_CAMPUS_CONFIG["name"],
        address=MRCET_CAMPUS_CONFIG["address"],
        city=MRCET_CAMPUS_CONFIG["city"],
        state=MRCET_CAMPUS_CONFIG["state"],
        country=MRCET_CAMPUS_CONFIG["country"],
        pin_code=MRCET_CAMPUS_CONFIG["pin_code"],
        campus_size_acres=MRCET_CAMPUS_CONFIG["campus_size_acres"],
        timezone=MRCET_CAMPUS_CONFIG["timezone"],
        center_coordinates=Coordinate(
            latitude=MRCET_CAMPUS_CONFIG["center_lat"], longitude=MRCET_CAMPUS_CONFIG["center_lng"]
        ),
        boundary_polygon=BoundaryPolygon(
            coordinates=[Coordinate(**coord) for coord in MRCET_CAMPUS_CONFIG["boundary_polygon"]]
        ),
        radius_meters=MRCET_CAMPUS_CONFIG["radius_meters"],
    )

    if dry_run:
        print(f"   [DRY RUN] Would create campus: {campus.name}")
        print(
            f"   - Center: ({campus.center_coordinates.latitude}, {campus.center_coordinates.longitude})"
        )
        print(f"   - Polygon vertices: {len(campus.boundary_polygon.coordinates)}")
    else:
        campus_id = await CampusService.create_campus(campus, created_by="migration_script")
        print(f"   ✅ Created campus: {campus_id}")


async def create_buildings(dry_run: bool = True):
    """Create building entities"""
    print("\n🏢 Creating Building Entities...")

    building = BuildingCreate(
        building_id=CI_BLOCK_CONFIG["building_id"],
        campus_id=CI_BLOCK_CONFIG["campus_id"],
        name=CI_BLOCK_CONFIG["name"],
        building_code=CI_BLOCK_CONFIG["building_code"],
        center_coordinates=Coordinate(
            latitude=CI_BLOCK_CONFIG["center_lat"], longitude=CI_BLOCK_CONFIG["center_lng"]
        ),
        radius_meters=CI_BLOCK_CONFIG["radius_meters"],
    )

    if dry_run:
        print(f"   [DRY RUN] Would create building: {building.name}")
        print(f"   - Campus: {building.campus_id}")
        print(
            f"   - Center: ({building.center_coordinates.latitude}, {building.center_coordinates.longitude})"
        )
    else:
        building_id = await BuildingService.create_building(building, created_by="migration_script")
        print(f"   ✅ Created building: {building_id}")


async def create_floors(dry_run: bool = True):
    """Create floor entities"""
    print("\n🏗️  Creating Floor Entities...")

    for floor_config in FLOORS:
        floor = FloorCreate(
            floor_id=floor_config["floor_id"],
            building_id=floor_config["building_id"],
            floor_number=floor_config["floor_number"],
            name=floor_config["name"],
        )

        if dry_run:
            print(f"   [DRY RUN] Would create floor: {floor.name} (Building: {floor.building_id})")
        else:
            floor_id = await FloorService.create_floor(floor, created_by="migration_script")
            print(f"   ✅ Created floor: {floor_id}")


def migrate_classrooms(dry_run: bool = True):
    """Migrate existing classroom documents to include hierarchy references"""
    print("\n🚪 Migrating Classrooms to Hierarchical Model...")

    classrooms = db.collection("classrooms").stream()
    updated_count = 0

    for classroom_doc in classrooms:
        classroom_id = classroom_doc.id
        classroom_data = classroom_doc.to_dict()

        # Determine floor based on room number (4000s = ground, 4100s = first floor)
        room_number = classroom_data.get("room_number", "")
        if room_number.startswith("400"):
            floor_id = "floor_ci_ground"
        elif room_number.startswith("410") or room_number.startswith("411"):
            floor_id = "floor_ci_first"
        else:
            print(f"   ⚠️  Cannot determine floor for room {room_number}, skipping")
            continue

        # Prepare updates
        updates = {
            "campus_id": "mrcet_main",
            "building_id": "building_ci_block",
            "floor_id": floor_id,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }

        if dry_run:
            print(f"   [DRY RUN] Would update {classroom_id}:")
            print(f"      + campus_id: {updates['campus_id']}")
            print(f"      + building_id: {updates['building_id']}")
            print(f"      + floor_id: {updates['floor_id']}")
        else:
            db.collection("classrooms").document(classroom_id).update(updates)
            updated_count += 1

    if not dry_run:
        print(f"   ✅ Updated {updated_count} classrooms with hierarchy references")


def migrate_infrastructure(dry_run: bool = True):
    """Migrate Wi-Fi and BLE infrastructure to new collections with hierarchy"""
    print("\n📡 Migrating Infrastructure...")

    # Note: This is a placeholder - actual infrastructure data needs to be collected manually
    print("   ⚠️  Infrastructure migration requires manual data collection:")
    print("      1. Survey each room to identify actual Wi-Fi APs (BSSIDs)")
    print("      2. Deploy and register BLE beacons")
    print("      3. Use Admin Portal to register infrastructure")
    print("   ℹ️  Skipping automated infrastructure migration")


# ============================================================================
# MAIN EXECUTION
# ============================================================================


async def main():
    parser = argparse.ArgumentParser(
        description="Migrate IntelliAttend to hierarchical spatial model"
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without executing")
    parser.add_argument("--execute", action="store_true", help="Execute migration")
    parser.add_argument("--rollback", type=str, help="Rollback from backup file")
    args = parser.parse_args()

    if args.rollback:
        print("\n🔄 ROLLBACK MODE")
        print("=" * 80)
        restore_collection(args.rollback, "classrooms")
        print("\n✅ Rollback complete!")
        return

    dry_run = not args.execute

    if dry_run:
        print("\n🔍 DRY RUN MODE - No changes will be made")
    else:
        print("\n⚠️  EXECUTE MODE - Changes will be written to database")
        print("=" * 80)

        # Create backups
        print("\n💾 Creating backups...")
        backup_collection("classrooms")
        backup_collection("campuses")
        backup_collection("buildings")
        backup_collection("floors")

    print("=" * 80)

    # Execute migration steps
    await create_campus(dry_run)
    await create_buildings(dry_run)
    await create_floors(dry_run)
    migrate_classrooms(dry_run)
    migrate_infrastructure(dry_run)

    print("\n" + "=" * 80)
    if dry_run:
        print("🔍 DRY RUN COMPLETE - No changes were made")
        print("   Run with --execute to apply changes")
    else:
        print("✅ MIGRATION COMPLETE!")
        print(f"   Backups stored in: {BACKUP_DIR.absolute()}")
        print("   To rollback, use: --rollback <backup_file>")
    print("=" * 80)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
