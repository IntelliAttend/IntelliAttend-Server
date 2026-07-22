#!/usr/bin/env python3
"""Seed course PDFs into R2 + database."""

import hashlib
import sys
import uuid
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))

import asyncio
from sqlalchemy import select
from app.core.config import settings
from app.core.database import get_session_factory
from app.models.resource import Resource
from app.services.storage.r2_client import get_r2_client

MAPPING = {
    "Deep Learning": ("R22A6605", "DL"),
    "NLP Lab": ("R22A6682", "NLP_Lab"),
    "NLP": ("R22A6603", "NLP"),
    "Natural Language Processing": ("R22A6603", "NLP"),
    "Cyber Security": ("R22A6201", "CyberSec"),
    "CYBER SECURITY": ("R22A6201", "CyberSec"),
    "Cloud Computing": ("PE-III", "Cloud"),
    "Computer Vision": ("PE-IV", "CV"),
}

SUBJECT_NAMES = {
    "R22A6605": "Deep Learning",
    "R22A6603": "Natural Language Processing",
    "R22A6682": "NLP Lab",
    "R22A6201": "Cyber Security Essentials",
    "PE-III": "Cloud Computing",
    "PE-IV": "Computer Vision",
}

PDF_DIR = Path("/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /IntelliAttend Stoarge/4-2 CSE-AIML")
INST_ID = "mrcet"
FACULTY_ID = "g_archana@mrcet.ac.in"


def find_subject(filename):
    lower = filename.lower()
    for pattern, val in MAPPING.items():
        if pattern.lower() in lower:
            return val
    return None


async def main():
    if not PDF_DIR.exists():
        print(f"❌ Directory not found: {PDF_DIR}")
        return

    pdf_files = list(PDF_DIR.glob("*.pdf"))
    if not pdf_files:
        print(f"❌ No PDFs found")
        return

    print("═══════════════════════════════════════════════")
    print("📚 IntelliAttend Course PDF Seeder")
    print("═══════════════════════════════════════════════")
    print(f"🪣 Bucket: {settings.R2_BUCKET_NAME}")
    print(f"🏫 Institution: {INST_ID}")
    print(f"👤 Faculty: {FACULTY_ID}")
    print("")

    client = get_r2_client()
    if not client:
        print("❌ R2 client not available")
        return

    success = 0
    failed = 0
    skipped = 0
    factory = get_session_factory()

    for pdf_file in pdf_files:
        info = find_subject(pdf_file.name)
        if info is None:
            print(f"⚠️  Skip: {pdf_file.name}")
            skipped += 1
            continue

        subject_code, short_name = info
        new_name = f"{short_name}_{subject_code}.pdf"
        file_data = pdf_file.read_bytes()
        file_size = len(file_data)
        file_hash = hashlib.sha256(file_data).hexdigest()

        print(f"📤 {pdf_file.name} → {new_name} ({subject_code})")

        # Upload to R2
        r2_key = f"{INST_ID}/resources/{subject_code}/college_shared/{uuid.uuid4()}.pdf"
        try:
            client.put_object(
                Bucket=settings.R2_BUCKET_NAME,
                Key=r2_key,
                Body=file_data,
                ContentType="application/pdf",
                Metadata={"subject_code": subject_code, "original_name": new_name},
            )
        except Exception as e:
            print(f"   ❌ R2 error: {e}")
            failed += 1
            continue

        print(f"   R2: {r2_key}")

        # Create DB record
        try:
            async with factory() as session:
                res = Resource(
                    id=str(uuid.uuid4()),
                    institution_id=INST_ID,
                    faculty_id=FACULTY_ID,
                    file_name=new_name,
                    storage_path=r2_key,
                    file_size=file_size,
                    mime_type="application/pdf",
                    sha256_hash=file_hash,
                    scope="college_shared",
                    subject_code=subject_code,
                    security_status="VERIFIED_SAFE",
                    is_active=True,
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
                )
                session.add(res)
                await session.commit()
                await session.refresh(res)
                print(f"   ✅ DB: {res.id[:8]}...")
                success += 1
        except Exception as e:
            print(f"   ❌ DB error: {e}")
            failed += 1

        print("")

    print("═══════════════════════════════════════════════")
    print(f"📊 Done: ✅ {success} | ❌ {failed} | ⚠️  {skipped}")
    print("═══════════════════════════════════════════════")

    if success > 0:
        print("\n📦 Resources in DB:")
        async with factory() as session:
            stmt = (
                select(Resource)
                .where(Resource.institution_id == INST_ID)
                .where(Resource.is_active == True)
                .where(Resource.subject_code.in_(list(SUBJECT_NAMES.keys())))
                .order_by(Resource.created_at.desc())
            )
            result = await session.execute(stmt)
            for r in result.scalars().all():
                print(f"   {r.file_name:<35} {r.subject_code:<10} {r.file_size / 1048576:.1f} MB")


if __name__ == "__main__":
    asyncio.run(main())
