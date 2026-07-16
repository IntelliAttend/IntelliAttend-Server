#!/usr/bin/env python3
"""Seed syllabus units for missing 4-2 CSE-AIML subjects."""

import asyncio
import json
import uuid
from datetime import datetime, timezone

import sys
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

from sqlalchemy import text
from app.core.database import get_session_factory

REGULATION_ID = "reg_r22_ci"
NOW = datetime.now(timezone.utc).replace(tzinfo=None)

SYLLABUS_DATA = {
    "R22A6682": [
        (1, "NLP Fundamentals & Text Processing", [
            "Tokenization and normalization techniques",
            "Stemming, lemmatization, and stop word removal",
            "N-gram language models",
            "Part-of-speech tagging",
            "Named Entity Recognition (NER)",
        ], 15),
        (2, "Text Representations & Embeddings", [
            "Bag of Words and TF-IDF",
            "Word2Vec (CBOW and Skip-gram)",
            "GloVe embeddings",
            "FastText and subword embeddings",
            "Contextual embeddings (ELMo)",
        ], 15),
        (3, "Sequence Models for NLP", [
            "Recurrent Neural Networks (RNN) for text",
            "Long Short-Term Memory (LSTM) networks",
            "Gated Recurrent Units (GRU)",
            "Sequence-to-sequence models",
            "Attention mechanisms",
        ], 15),
        (4, "Transformer & Large Language Models", [
            "Transformer architecture (self-attention, multi-head attention)",
            "BERT and masked language modeling",
            "GPT and autoregressive language modeling",
            "Fine-tuning pre-trained models",
            "Prompt engineering and in-context learning",
        ], 15),
        (5, "Advanced NLP Applications", [
            "Machine translation and evaluation metrics (BLEU, ROUGE)",
            "Sentiment analysis and opinion mining",
            "Text summarization (extractive and abstractive)",
            "Question answering systems",
            "Dialogue systems and chatbots",
        ], 15),
    ],
    "R22A0522": [
        (1, "Cloud Computing Fundamentals", [
            "Definition, characteristics, and service models (IaaS, PaaS, SaaS)",
            "Deployment models: public, private, hybrid, community cloud",
            "Virtualization technologies and hypervisors",
            "Cloud architecture and reference models",
            "Benefits, challenges, and adoption strategies",
        ], 15),
        (2, "Cloud Infrastructure & Services", [
            "Compute services: VMs, containers, serverless (AWS Lambda, Azure Functions)",
            "Storage services: object, block, and file storage",
            "Networking in the cloud: VPCs, load balancers, CDNs",
            "Database services: RDS, NoSQL, managed databases",
            "Resource provisioning and auto-scaling",
        ], 15),
        (3, "Cloud Platform Deep Dive", [
            "AWS core services (EC2, S3, Lambda, RDS, IAM)",
            "Microsoft Azure services (VMs, Blob Storage, Functions, AD)",
            "Google Cloud Platform (Compute Engine, Cloud Storage, Cloud Functions)",
            "Multi-cloud and hybrid cloud strategies",
            "Cloud marketplace and service catalogs",
        ], 15),
        (4, "Cloud Security & DevOps", [
            "Identity and access management in cloud",
            "Encryption, key management, and data protection",
            "Compliance frameworks (SOC 2, ISO 27001, GDPR)",
            "CI/CD pipelines in cloud environments",
            "Infrastructure as Code (Terraform, CloudFormation)",
        ], 15),
        (5, "Emerging Trends & Case Studies", [
            "Edge computing and fog computing",
            "Cloud-native development and microservices",
            "Kubernetes and container orchestration",
            "Cost optimization and FinOps",
            "Real-world cloud migration case studies",
        ], 15),
    ],
    "R22A6606": [
        (1, "Image Processing Fundamentals", [
            "Digital image representation and color spaces",
            "Image enhancement: filtering, histogram equalization",
            "Edge detection (Sobel, Canny, Laplacian)",
            "Morphological operations",
            "Image segmentation (thresholding, region-based, watershed)",
        ], 15),
        (2, "Feature Extraction & Classical Methods", [
            "Feature detection: corners, blobs, edges",
            "SIFT, SURF, and ORB feature descriptors",
            "Histogram of Oriented Gradients (HOG)",
            "Template matching and correlation",
            "Shape descriptors and contour analysis",
        ], 15),
        (3, "Deep Learning for Vision", [
            "Convolutional Neural Networks (CNN) architecture",
            "Classic architectures: LeNet, AlexNet, VGG, ResNet",
            "Transfer learning and fine-tuning for vision tasks",
            "Data augmentation strategies",
            "Batch normalization and regularization techniques",
        ], 15),
        (4, "Object Detection & Segmentation", [
            "R-CNN family (R-CNN, Fast R-CNN, Faster R-CNN)",
            "YOLO and SSD single-shot detectors",
            "Feature Pyramid Networks (FPN)",
            "Semantic segmentation (FCN, U-Net)",
            "Instance and panoptic segmentation",
        ], 15),
        (5, "Advanced Vision Applications", [
            "Face detection and recognition (ArcFace, FaceNet)",
            "Pose estimation (OpenPose, MediaPipe)",
            "Optical flow and video analysis",
            "Generative models for vision (GANs, Diffusion models)",
            "Real-time deployment and edge inference",
        ], 15),
    ],
}


async def main():
    factory = get_session_factory()
    count = 0

    async with factory() as session:
        for course_code, units in SYLLABUS_DATA.items():
            for (unit_num, title, topics, hours) in units:
                uid = str(uuid.uuid4())
                await session.execute(text("""
                    INSERT INTO syllabus_units (id, course_code, regulation_id, unit_number, title, topics, hours, created_at)
                    VALUES (:id, :code, :reg_id, :unit_num, :title, CAST(:topics AS json), :hours, :now)
                    ON CONFLICT (course_code, regulation_id, unit_number) DO UPDATE
                        SET title = EXCLUDED.title,
                            topics = EXCLUDED.topics,
                            hours = EXCLUDED.hours
                """), {
                    "id": uid, "code": course_code, "reg_id": REGULATION_ID,
                    "unit_num": unit_num, "title": title,
                    "topics": json.dumps(topics),
                    "hours": hours, "now": NOW,
                })
                count += 1

            # Also ensure subject_syllabi entry exists
            await session.execute(text("""
                INSERT INTO subject_syllabi (id, course_code, regulation_id, subject_type, year, semester,
                    semester_number, lectures_per_week, tutorials_per_week, practicals_per_week, credits,
                    max_marks_internal, max_marks_external, is_mandatory_noncredit, is_elective,
                    elective_pool, created_at, updated_at)
                VALUES (:id, :code, :reg_id, :stype, :year, :sem, :sem_num, :L, :T, :P, :credits,
                    :int_m, :ext_m, false, false, NULL, :now, :now)
                ON CONFLICT (course_code, regulation_id) DO NOTHING
            """), {
                "id": str(uuid.uuid4()), "code": course_code, "reg_id": REGULATION_ID,
                "stype": "lab" if course_code == "R22A6682" else "elective",
                "year": 4, "sem": 2, "sem_num": 8,
                "L": 0 if course_code == "R22A6682" else 3,
                "T": 0, "P": 2 if course_code == "R22A6682" else 0,
                "credits": 1 if course_code == "R22A6682" else 3,
                "int_m": 40, "ext_m": 60, "now": NOW,
            })

        await session.commit()
        print(f"✅ Seeded {count} syllabus units for 3 subjects")
        print(f"   R22A6682 (NLP Lab): 5 units")
        print(f"   R22A0522 (Cloud Computing): 5 units")
        print(f"   R22A6606 (Computer Vision): 5 units")


if __name__ == "__main__":
    asyncio.run(main())
