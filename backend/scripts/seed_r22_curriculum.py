#!/usr/bin/env python3
"""
seed_r22_curriculum.py
======================
Comprehensive seed for MRCET B.Tech CSE(AI&ML) R22 curriculum data.

Sourced from HEJWVGCD.MD — seeds the COMPLETE academic blueprint:
  - R22 Academic Regulation metadata
  - All 8 semesters of courses (using official R22 subject codes)
  - Professional electives (24 CBCS pool subjects)
  - Open electives (14 subjects)
  - Unit-by-unit syllabus for every subject
  - Lab experiments (week-by-week) for all practical courses
  - Textbooks & reference books per subject
  - Course Outcomes (CO1-CO5) per subject

Also updates infrastructure (CI Block rooms and labs).

Students are CURRENTLY in IV Year I Sem (7th semester).
This means they've completed semesters 1-6.

IDEMPOTENT: safe to run multiple times.
"""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school"
)

INSTITUTION_ID = "mrcet_001"
REGULATION_ID = "reg_r22_ci"

# ─────────────────────────────────────────────────────────────────────────────
# R22 Regulation metadata
# ─────────────────────────────────────────────────────────────────────────────

REGULATION = {
    "id": REGULATION_ID,
    "code": "R22",
    "name": "B.Tech Academic Regulations R22 — MRCET",
    "institution_id": INSTITUTION_ID,
    "effective_year": 2022,
    "total_credits": 160,
    "min_attendance_pct": 75,
    "condonation_min_pct": 65,
    "duration_years": 4,
    "max_years": 8,
    "min_cgpa": 5.0,
    "program": "B.Tech CSE (AI&ML)",
    "grading_scale": {
        "O":  {"points": 10, "label": "Outstanding",     "min_pct": 90},
        "A+": {"points": 9,  "label": "Excellent",       "min_pct": 80},
        "A":  {"points": 8,  "label": "Very Good",       "min_pct": 70},
        "B+": {"points": 7,  "label": "Good",            "min_pct": 60},
        "B":  {"points": 6,  "label": "Average",         "min_pct": 50},
        "C":  {"points": 5,  "label": "Pass",            "min_pct": 40},
        "F":  {"points": 0,  "label": "Fail",            "min_pct": 0},
        "Ab": {"points": 0,  "label": "Absent",          "min_pct": 0},
    },
}

# ─────────────────────────────────────────────────────────────────────────────
# COURSE STRUCTURE — All 8 Semesters
# Format: (code, name, short_name, year, sem, sem_number, type, L, T, P, credits, int, ext, mandatory_nc, elective, pool)
# ─────────────────────────────────────────────────────────────────────────────

COURSES_ALL_SEMESTERS = [
    # ── I Year I Sem (Semester 1) ──────────────────────────────────────────
    ("R22A0001",  "English",                                        "English",      1, 1, 1, "theory",   2, 0, 0,   2,   40, 60, False, False, None),
    ("R22A0023",  "Mathematics – I",                               "Maths-I",      1, 1, 1, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0201",  "Principles of Electrical and Electronics Engg", "PEEE",         1, 1, 1, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0301",  "Computer Aided Engineering Graphics",           "CAEG",         1, 1, 1, "drawing",  2, 0, 3,   4,   40, 60, False, False, None),
    ("R22A0501",  "Programming for Problem Solving",               "PPS",          1, 1, 1, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0081",  "English Language and Communication Skills Lab", "ELCS Lab",     1, 1, 1, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0281",  "PEEE Lab",                                      "PEEE Lab",     1, 1, 1, "lab",      0, 0, 3, 1.5,   40, 60, False, False, None),
    ("R22A0581",  "Programming for Problem Solving Lab",           "PPS Lab",      1, 1, 1, "lab",      0, 0, 3, 1.5,   40, 60, False, False, None),
    ("R22A0004",  "Environmental Science",                         "EnvSci",       1, 1, 1, "mandatory_noncredit", 2, 0, 0, 0, 40, 60, True,  False, None),

    # ── I Year II Sem (Semester 2) ─────────────────────────────────────────
    ("R22A0002",  "Professional English",                          "ProfEng",      1, 2, 2, "theory",   2, 0, 0,   2,   40, 60, False, False, None),
    ("R22A0024",  "Mathematics – II",                              "Maths-II",     1, 2, 2, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0021",  "Applied Physics",                               "AppPhysics",   1, 2, 2, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0022",  "Engineering Chemistry",                         "EnggChem",     1, 2, 2, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0502",  "Problem Solving using Python Programming",      "PSuPP",        1, 2, 2, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0082",  "Applied Physics / Engineering Chemistry Lab",   "Phys/Chem Lab",1, 2, 2, "lab",      0, 0, 3, 1.5,   40, 60, False, False, None),
    ("R22A0582",  "Problem Solving using Python Programming Lab",  "PSuPP Lab",    1, 2, 2, "lab",      0, 0, 3, 1.5,   40, 60, False, False, None),
    ("R22A0083",  "Engineering and Computing Hardware Workshop",   "ECHW",         1, 2, 2, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0003",  "Human Values and Professional Ethics",          "HVPE",         1, 2, 2, "mandatory_noncredit", 2, 0, 0, 0, 40, 60, True,  False, None),

    # ── II Year I Sem (Semester 3) ─────────────────────────────────────────
    ("R22A0027",  "Statistical Inference and Stochastic Process",  "SISP",         2, 1, 3, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0503",  "Data Structures",                               "DS",           2, 1, 3, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0561",  "Computer Organization and Architecture",        "COA",          2, 1, 3, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0505",  "Software Engineering",                          "SE",           2, 1, 3, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0509",  "Operating Systems",                             "OS",           2, 1, 3, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0583",  "Data Structures Lab",                           "DS Lab",       2, 1, 3, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0587",  "Operating Systems Lab",                         "OS Lab",       2, 1, 3, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0585",  "Software Engineering Lab",                      "SE Lab",       2, 1, 3, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0061",  "Public Policy & Governance",                    "PPG",          2, 1, 3, "mandatory_noncredit", 3, 0, 0, 0, 100, 0, True, False, None),

    # ── II Year II Sem (Semester 4) ────────────────────────────────────────
    ("R22A0028",  "Discrete Mathematics",                          "DM",           2, 2, 4, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A1201",  "Automata Theory and Compiler Design",           "ATCD",         2, 2, 4, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A0504",  "Database Management Systems",                   "DBMS",         2, 2, 4, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6601",  "Artificial Intelligence",                       "AI",           2, 2, 4, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0507",  "Object Oriented Programming through Java",      "OOP Java",     2, 2, 4, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0584",  "Database Management Systems Lab",               "DBMS Lab",     2, 2, 4, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0586",  "OOP through Java Lab",                          "Java Lab",     2, 2, 4, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A6691",  "Industry Oriented Project",                     "IOP",          2, 2, 4, "project",  0, 0, 4,   2,   40, 60, False, False, None),
    ("R22A0005",  "Foreign Language: French",                      "French",       2, 2, 4, "mandatory_noncredit", 0, 0, 2, 0, 100, 0, True, False, None),

    # ── III Year I Sem (Semester 5) ────────────────────────────────────────
    ("R22A6617",  "Design and Analysis of Computer Algorithms",    "DACA",         3, 1, 5, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6602",  "Machine Learning",                              "ML",           3, 1, 5, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0512",  "Computer Networks",                             "CN",           3, 1, 5, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6681",  "Machine Learning Lab",                          "ML Lab",       3, 1, 5, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0596",  "Computer Networks Lab",                         "CN Lab",       3, 1, 5, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A6692",  "Application Development-I",                     "AppDev-I",     3, 1, 5, "project",  0, 0, 4,   2,   40, 60, False, False, None),
    ("R22A0084",  "Professional Development Skills-I",             "PDS-I",        3, 1, 5, "lab",      0, 0, 2,   1,   40, 60, False, False, None),

    # ── III Year II Sem (Semester 6) ───────────────────────────────────────
    ("R22A0517",  "Big Data Analytics",                            "BDA",          3, 2, 6, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0513",  "Full Stack Development",                        "FSD",          3, 2, 6, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6604",  "Knowledge Representation and Reasoning",        "KRR",          3, 2, 6, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A0590",  "Big Data Analytics Lab",                        "BDA Lab",      3, 2, 6, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A0589",  "Full Stack Development Lab",                    "FSD Lab",      3, 2, 6, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A6693",  "Application Development-II",                    "AppDev-II",    3, 2, 6, "project",  0, 0, 4,   2,   40, 60, False, False, None),
    ("R22A0085",  "Professional Development Skills-II",            "PDS-II",       3, 2, 6, "lab",      0, 0, 2,   1,   40, 60, False, False, None),

    # ── IV Year I Sem (Semester 7) — CURRENT SEMESTER ──────────────────────
    ("R22A6605",  "Deep Learning",                                 "DL",           4, 1, 7, "theory",   3, 1, 0,   4,   40, 60, False, False, None),
    ("R22A6603",  "Natural Language Processing",                   "NLP",          4, 1, 7, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6201",  "Cyber Security Essentials",                     "CSE",          4, 1, 7, "theory",   3, 0, 0,   3,   40, 60, False, False, None),
    ("R22A6682",  "Natural Language Processing Lab",               "NLP Lab",      4, 1, 7, "lab",      0, 0, 2,   1,   40, 60, False, False, None),
    ("R22A6694",  "Project Phase-I",                              "Project-I",    4, 1, 7, "project",  0, 0, 6,   3,   40, 60, False, False, None),

    # ── IV Year II Sem (Semester 8) ────────────────────────────────────────
    ("R22A0334",  "Innovation, Start-Up & Entrepreneurship",       "ISE",          4, 2, 8, "theory",   4, 0, 0,   4,   40, 60, False, False, None),
    ("R22A6695",  "Project Phase-II",                             "Project-II",   4, 2, 8, "project",  0, 0,20,  10,   80,120, False, False, None),

    # ── Professional Electives (CBCS Pool) ────────────────────────────────
    ("R22A1206",  "Mobile Application Development",               "MAD",          0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A6707",  "Introduction to Data Science",                 "IDS",          0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A0515",  "Image Processing",                             "IP",           0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A0568",  "Computer Graphics",                            "CG",           0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A6609",  "Data Warehousing and Business Intelligence",   "DWBI",         0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A6616",  "Web Technologies (Java Stack-2)",              "WebTech",      0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_5"),
    ("R22A0518",  "Scripting Languages",                          "SL",           0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_6"),
    ("R22A6612",  "Speech and Video Processing",                  "SVP",          0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_6"),
    ("R22A6606",  "Computer Vision",                              "CV",           0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A0525",  "Augmented Reality & Virtual Reality",          "AR&VR",        0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A0569",  "Web Security",                                 "WebSec",       0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A6614",  "Nature Inspired Computing",                    "NIC",          0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A0522",  "Cloud Computing",                              "CC",           0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A0532",  "Game Theory",                                  "GT",           0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A6607",  "Expert Systems",                               "ES",           0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A6214",  "Database Security",                            "DBSec",        0, 0, 7, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_7"),
    ("R22A0529",  "Quantum Computing",                            "QC",           0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6608",  "Text Analytics",                               "TA",           0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A0564",  "Mobile Computing",                             "MC",           0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6610",  "Social Network Analysis",                      "SNA",          0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6613",  "Cognitive Computing",                          "CogComp",      0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6611",  "Generative AI",                                "GenAI",        0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6705",  "Data Handling and Visualization",              "DHV",          0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),
    ("R22A6615",  "Federated Machine Learning",                   "FML",          0, 0, 8, "theory",   3, 0, 0,   3,   40, 60, False, True, "professional_8"),

    # ── Open Electives ─────────────────────────────────────────────────────
    ("R22A1251",  "Web Development",                              "WebDev",       0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A2151",  "Intellectual Property Rights",                 "IPR",          0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A0551",  "Java Programming",                             "Java",         0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A0351",  "Robotics and Automation",                      "Robotics",     0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A0451",  "Electronics for Health Care",                  "ElecHC",       0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A0251",  "Renewable Energy Sources",                     "RES",          0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A6751",  "Principles of Data Science",                   "PDS",          0, 0, 5, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_1"),
    ("R22A0553",  "Database Systems",                             "DBSys",        0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A6753",  "Big Data Architecture",                        "BDA-OE",       0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A0352",  "Design Thinking",                              "DT",           0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A0552",  "Principles of Cloud Computing",                "PCC",          0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A6951",  "IoT & Its Applications",                       "IoT",          0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A2152",  "Nano Materials",                               "Nano",         0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
    ("R22A0252",  "Electrical and Hybrid Vehicles",               "EHV",          0, 0, 6, "theory",   3, 0, 0,   3,   40, 60, False, True, "open_2"),
]

# ─────────────────────────────────────────────────────────────────────────────
# SYLLABUS DATA — Unit-level topics for every subject
# ─────────────────────────────────────────────────────────────────────────────

# Format: course_code -> list of (unit_number, title, [topics...], hours)
SYLLABUS_UNITS = {

    # ── R22A0001: English ─────────────────────────────────────────────────
    "R22A0001": [
        (1, "UNIT I: J K Rowling's Convocation Speech & Grammar",
         ["J K Rowling's Convocation Speech at Harvard", "Grammar – Tenses and Question Tags",
          "Vocabulary – Word Formation and Affixes", "Writing – Paragraph Writing",
          "Reading – The art of skimming and scanning", "Reading Exercise Type 1"], None),
        (2, "UNIT II: The Road Not Taken & Writing Skills",
         ["'The Road not taken' by Robert Frost", "Grammar – Direct and Indirect Speech",
          "Vocabulary – One-Word Substitutes, Standard Abbreviations, Synonyms and Antonyms",
          "Writing – Essay Writing (Introduction, body and conclusion)",
          "Reading – Intensive and Extensive Reading", "Reading Exercise Type 2"], None),
        (3, "UNIT III: Satya Nadella's Email & Communication",
         ["Satya Nadella's Email to His Employees on his First Day as CEO",
          "Grammar – Voices (Active and Passive)",
          "Vocabulary – Transitive and Intransitive Verbs",
          "Writing – E-mail Writing, Letter Writing (complaints, requisitions, apologies)",
          "Reading Comprehension – Reading Exercise Type 3"], None),
        (4, "UNIT IV: Abraham Lincoln's Letter & Precis Writing",
         ["Abraham Lincoln's Letter to His Son's Teacher",
          "Grammar – Articles and Punctuation",
          "Vocabulary – Phrasal Verbs",
          "Writing – Précis Writing",
          "Reading Exercise Type 4 – Cloze test"], None),
        (5, "UNIT V: Abdul Kalam's Biography & Professional Writing",
         ["Abdul Kalam's Biography",
          "Grammar – Subject-Verb Agreement, Noun-Pronoun Agreement",
          "Vocabulary – Commonly Confused Words",
          "Writing – Memo Writing",
          "Reading Exercise Type 5 – Identifying errors"], None),
    ],

    # ── R22A0023: Mathematics – I ─────────────────────────────────────────
    "R22A0023": [
        (1, "UNIT I: Matrices",
         ["Introduction and Types of matrices", "Rank of a matrix – Echelon form and Normal form",
          "Consistency of system of linear equations (Homogeneous and Non-Homogeneous)",
          "Gauss elimination method", "Gauss-Siedel iteration method"], None),
        (2, "UNIT II: Eigen Values and Eigen Vectors",
         ["Linear dependence and independence of vectors",
          "Eigen values and Eigen vectors and their properties",
          "Diagonalisation of a matrix", "Cayley-Hamilton theorem",
          "Finding inverse and power of a matrix by Cayley-Hamilton Theorem",
          "Quadratic forms and Nature of the Quadratic Forms",
          "Reduction of Quadratic form to canonical forms by Orthogonal Transformation"], None),
        (3, "UNIT III: Multi Variable Calculus (Differentiation)",
         ["Functions of two variables, Limit and Continuity",
          "Partial derivatives", "Total differential and differentiability",
          "Derivatives of composite and implicit functions",
          "Jacobian – functional dependence and independence",
          "Maxima and minima and saddle points",
          "Method of Lagrange multipliers",
          "Taylor's theorem for two variables"], None),
        (4, "UNIT IV: First Order Ordinary Differential Equations",
         ["Exact differential equations",
          "Equations reducible to exact form",
          "Applications: Newton's law of cooling, Law of natural growth and decay",
          "Equations not of first degree – solvable for p, x, y",
          "Clairaut's type equations"], None),
        (5, "UNIT V: Differential Equations of Higher Order",
         ["Linear differential equations of second and higher order with constant coefficients",
          "Non-homogeneous terms of type f(x) = e^ax, sin(ax), cos(ax), x^n",
          "Method of variation of parameters",
          "Cauchy's Euler equation", "Legendre's equation"], None),
    ],

    # ── R22A0501: Programming for Problem Solving ─────────────────────────
    "R22A0501": [
        (1, "UNIT I: Introduction to Programming and C",
         ["Computer Languages and Compilers", "Representation of Algorithms and Flowcharts",
          "Structure of a C Program", "I/O with scanf() and printf()",
          "C Tokens – Keywords, Identifiers, Constants, Variables",
          "Data types, Operators, Expressions and precedence",
          "Expression evaluation and Type conversion"], None),
        (2, "UNIT II: Conditional Branching and Arrays",
         ["Control Structures – if, switch statements, nested if-else",
          "Iteration – while, do-while, for loops, nested loops",
          "goto, break and continue statements",
          "Arrays – Definition, one and two dimensional arrays",
          "Creating, accessing and manipulating elements of arrays"], None),
        (3, "UNIT III: Functions",
         ["Declaring a function, Categories of functions",
          "Passing parameters – call by value, call by reference",
          "Passing arrays to functions",
          "Scope – Local vs Global, Storage classes",
          "Recursion with example programs"], None),
        (4, "UNIT IV: Strings and Pointers",
         ["Strings – Declaration, Initialization, string I/O functions",
          "String manipulation functions, Array of Strings",
          "Pointers – Definition, Declaration and Initialization",
          "Accessing variables through pointers",
          "Pointers to arrays, functions, structures",
          "Command line arguments, Enumeration data type",
          "Dynamic Memory Management – malloc, calloc, realloc, free"], None),
        (5, "UNIT V: Structures and File Handling",
         ["Structures – Defining, Declaration, Initialization",
          "Array of structures, Unions",
          "Files – Text and Binary files",
          "Opening and Closing files, File I/O functions",
          "Creating, Reading and Writing text files",
          "Appending data to existing files"], None),
    ],

    # ── R22A0024: Mathematics – II ────────────────────────────────────────
    "R22A0024": [
        (1, "UNIT I: Interpolation and Curve Fitting",
         ["Errors in polynomial interpolation", "Finite differences – Forward, Backward, Central",
          "Newton's formulae for interpolation", "Gauss's central difference formulae",
          "Lagrange's Interpolation", "Curve fitting – straight line, second degree, exponential, power curves",
          "Method of least squares"], None),
        (2, "UNIT II: Numerical Methods",
         ["Bisection Method", "Method of false position", "Newton Raphson method",
          "Numerical integration – Trapezoidal rule, Simpson's 1/3rd and 3/8th rules",
          "Numerical ODE – Taylor's series method", "Euler's method and Modified Euler's method",
          "Runge-Kutta fourth order method"], None),
        (3, "UNIT III: Partial Differential Equations",
         ["Formation of PDE by elimination of arbitrary constants and functions",
          "Solutions of first order Lagrange's linear equation",
          "Non-linear equations, Charpit's method",
          "Method of separation of variables for second order equations",
          "Applications to heat equation"], None),
        (4, "UNIT IV: Double and Triple Integrals",
         ["Double integrals (Cartesian and polar)",
          "Triple integrals (Cartesian and polar)",
          "Change of order of integration in double integrals",
          "Change of variables – Cartesian to polar",
          "Applications – Areas (double integrals) and volumes (double and triple integrals)"], None),
        (5, "UNIT V: Vector Calculus",
         ["Scalar and vector point functions", "Directional derivative",
          "Gradient, Divergence, Curl and their related properties",
          "Laplacian operator",
          "Line integral – work done", "Surface integrals, Volume integral",
          "Green's Theorem, Stoke's Theorem, Gauss's Divergence Theorem"], None),
    ],

    # ── R22A0502: Problem Solving using Python ────────────────────────────
    "R22A0502": [
        (1, "UNIT I: Python Fundamentals",
         ["Introduction to Python", "Data types – int, float, str, bool, list, tuple, dict, set",
          "Variables and Keywords", "Operators – arithmetic, relational, logical, bitwise",
          "Input/Output functions", "Type conversion and casting"], None),
        (2, "UNIT II: Control Flow and Functions",
         ["Conditional statements – if, elif, else",
          "Loops – for, while, nested loops",
          "Functions – definition, arguments, return values",
          "Default and keyword arguments",
          "Lambda functions", "Recursion"], None),
        (3, "UNIT III: Data Structures in Python",
         ["Lists – creation, slicing, methods",
          "Tuples – immutability and operations",
          "Dictionaries – key-value pairs, methods",
          "Sets – operations and methods",
          "Comprehensions – list, dict, set"], None),
        (4, "UNIT IV: OOP in Python",
         ["Classes and Objects", "Constructor (__init__)",
          "Instance and class variables", "Inheritance – single, multiple",
          "Method overriding and overloading",
          "Encapsulation and Polymorphism"], None),
        (5, "UNIT V: File Handling and Exceptions",
         ["File I/O – reading and writing text files",
          "Binary files and pickling",
          "Exception handling – try, except, finally, raise",
          "Built-in exceptions", "Regular expressions basics"], None),
    ],

    # ── R22A0503: Data Structures ─────────────────────────────────────────
    "R22A0503": [
        (1, "UNIT I: Introduction and Linear Data Structures",
         ["Introduction to Data Structures", "Abstract Data Types",
          "Arrays – single and multi-dimensional",
          "Stacks – implementation and applications",
          "Queues – types (simple, circular, priority, double-ended)"], None),
        (2, "UNIT II: Linked Lists",
         ["Singly Linked List – insertion, deletion, traversal",
          "Doubly Linked List – operations",
          "Circular Linked List",
          "Applications of Linked Lists"], None),
        (3, "UNIT III: Trees",
         ["Binary Trees – representation and traversals (In, Pre, Post order)",
          "Binary Search Tree – insertion, deletion, search",
          "AVL Trees – rotations and balancing",
          "Heap – min-heap, max-heap, heapify"], None),
        (4, "UNIT IV: Graphs",
         ["Graph representation – Adjacency Matrix and List",
          "Graph traversals – BFS and DFS",
          "Spanning Trees – Kruskal's and Prim's algorithms",
          "Shortest Path – Dijkstra's algorithm",
          "Topological sorting"], None),
        (5, "UNIT V: Searching and Sorting",
         ["Linear search and Binary search",
          "Bubble sort, Selection sort, Insertion sort",
          "Merge sort, Quick sort",
          "Heap sort",
          "Hashing – hash functions, collision resolution"], None),
    ],

    # ── R22A6601: Artificial Intelligence ────────────────────────────────
    "R22A6601": [
        (1, "UNIT I: Introduction to AI",
         ["What is AI – Definitions and scope", "AI problems – Tic-Tac-Toe, Chess, Missionaries",
          "Turing Test and PEAS descriptions",
          "AI task environments – properties",
          "Agents and architecture – simple reflex, model-based, goal-based, utility-based",
          "State space search – operators, goal state"], None),
        (2, "UNIT II: Search Techniques",
         ["Uninformed search – BFS, DFS, DLS, IDDFS",
          "Informed search – Best-first search, Greedy search, A* algorithm",
          "AO* algorithm", "Constraint Satisfaction Problems",
          "Minimax algorithm for game playing",
          "Alpha-Beta pruning"], None),
        (3, "UNIT III: Knowledge Representation",
         ["Propositional Logic – syntax, semantics, inference rules",
          "First Order Predicate Logic – quantifiers, unification",
          "Forward and Backward chaining",
          "Resolution principle",
          "Semantic Nets, Frames, Scripts"], None),
        (4, "UNIT IV: Uncertain Knowledge and Reasoning",
         ["Probability theory for AI", "Bayes' theorem and Bayesian networks",
          "Fuzzy logic – membership functions", "Certainty factors",
          "Dempster-Shafer theory"], None),
        (5, "UNIT V: Learning and Neural Networks",
         ["Types of machine learning – supervised, unsupervised, reinforcement",
          "Decision trees – ID3 algorithm",
          "Artificial Neural Networks – perceptron, MLP",
          "Backpropagation algorithm",
          "Applications of AI – NLP, vision, expert systems"], None),
    ],

    # ── R22A6602: Machine Learning ────────────────────────────────────────
    "R22A6602": [
        (1, "UNIT I: Introduction to Machine Learning",
         ["Definition and applications of ML",
          "Types – Supervised, Unsupervised, Semi-supervised, Reinforcement",
          "Hypothesis space and inductive bias",
          "Overfitting and underfitting",
          "Evaluation metrics – accuracy, precision, recall, F1, ROC"], None),
        (2, "UNIT II: Supervised Learning Algorithms",
         ["Linear Regression – simple and multiple",
          "Logistic Regression",
          "K-Nearest Neighbors (KNN)",
          "Support Vector Machines (SVM)",
          "Decision Trees and Random Forests",
          "Naive Bayes classifier"], None),
        (3, "UNIT III: Unsupervised Learning",
         ["K-means clustering", "Hierarchical clustering",
          "DBSCAN algorithm",
          "Principal Component Analysis (PCA)",
          "Dimensionality reduction techniques",
          "Association rule mining – Apriori, FP-Growth"], None),
        (4, "UNIT IV: Advanced ML Techniques",
         ["Ensemble methods – Bagging, Boosting, AdaBoost, Gradient Boosting",
          "Artificial Neural Networks – architecture, activation functions",
          "Backpropagation and gradient descent",
          "Regularization – L1, L2, Dropout",
          "Cross-validation and hyperparameter tuning"], None),
        (5, "UNIT V: Deep Learning Foundations",
         ["Convolutional Neural Networks (CNN) – architecture",
          "Recurrent Neural Networks (RNN) and LSTM",
          "Transfer learning concepts",
          "Applications in image classification, NLP",
          "Introduction to TensorFlow and Keras"], None),
    ],

    # ── R22A6605: Deep Learning ───────────────────────────────────────────
    "R22A6605": [
        (1, "UNIT I: Fundamentals of Deep Learning",
         ["History and motivation for deep learning",
          "Multilayer Perceptrons – forward and backward pass",
          "Activation functions – Sigmoid, ReLU, Tanh, Leaky ReLU, Softmax",
          "Loss functions – MSE, Cross-entropy",
          "Gradient descent variants – SGD, Mini-batch, Momentum, Adam",
          "Regularization – L1, L2, Dropout, Batch Normalization"], 4),
        (2, "UNIT II: Convolutional Neural Networks (CNN)",
         ["Convolutional layers – filters, stride, padding",
          "Pooling layers – max pooling, average pooling",
          "CNN architectures – LeNet, AlexNet, VGG, ResNet, Inception",
          "Transfer learning and fine-tuning",
          "Object detection – YOLO, R-CNN, Faster R-CNN",
          "Image segmentation"], 4),
        (3, "UNIT III: Recurrent Neural Networks (RNN)",
         ["Sequence modeling and RNN architecture",
          "Vanishing and exploding gradients",
          "Long Short-Term Memory (LSTM) – gates and architecture",
          "Gated Recurrent Units (GRU)",
          "Bidirectional RNNs",
          "Applications – time series, text generation"], 4),
        (4, "UNIT IV: Attention Mechanisms and Transformers",
         ["Self-attention mechanism",
          "Multi-head attention",
          "Transformer architecture – encoder-decoder",
          "Positional encoding",
          "BERT and GPT architectures overview",
          "Applications in NLP and vision"], 4),
        (5, "UNIT V: Generative Models and Advanced Topics",
         ["Autoencoders – vanilla and variational (VAE)",
          "Generative Adversarial Networks (GAN) – DCGAN, WGAN",
          "Reinforcement learning fundamentals – Q-learning, DQN",
          "Federated learning concepts",
          "Model deployment and TensorFlow/PyTorch practices"], 4),
    ],

    # ── R22A6603: Natural Language Processing ────────────────────────────
    "R22A6603": [
        (1, "UNIT I: Introduction to NLP",
         ["History and applications of NLP",
          "Levels of NLP – morphological, lexical, syntactic, semantic, discourse",
          "Text preprocessing – tokenization, stemming, lemmatization",
          "Stop word removal, POS tagging",
          "Regular expressions in NLP",
          "Corpus and lexical resources – WordNet"], None),
        (2, "UNIT II: Language Modeling",
         ["N-gram language models", "Smoothing techniques – Laplace, Kneser-Ney",
          "Perplexity evaluation", "Statistical parsing",
          "Hidden Markov Models (HMM) for POS tagging",
          "Context-free grammars (CFG) and parsing"], None),
        (3, "UNIT III: Information Extraction",
         ["Named Entity Recognition (NER)",
          "Information retrieval – TF-IDF, BM25",
          "Relation extraction",
          "Coreference resolution",
          "Sentiment analysis – lexicon-based and ML-based"], None),
        (4, "UNIT IV: Machine Translation and Summarization",
         ["Statistical Machine Translation",
          "Sequence-to-Sequence models with attention",
          "Transformer-based translation (BERT, T5)",
          "Extractive and abstractive text summarization",
          "Question answering systems"], None),
        (5, "UNIT V: Advanced NLP and Applications",
         ["Pre-trained language models – BERT, GPT, RoBERTa",
          "Fine-tuning for downstream tasks",
          "Dialogue systems and chatbots",
          "Speech recognition basics",
          "Ethics in NLP – bias and fairness"], None),
    ],

    # ── R22A6201: Cyber Security Essentials ──────────────────────────────
    "R22A6201": [
        (1, "UNIT I: Introduction to Cyber Security",
         ["Basic Cyber Security Concepts", "Layers of security",
          "Vulnerability, Threat and Harmful Acts",
          "Internet Governance – Challenges and Constraints",
          "CIA Triad – Confidentiality, Integrity, Availability",
          "Motive of attackers – active and passive attacks",
          "Software attacks, Hardware attacks",
          "Cyber Warfare, Cyber Crime, Cyber Terrorism, Cyber Espionage",
          "Comprehensive Cyber Security Policy"], None),
        (2, "UNIT II: Cyberspace and Law & Cyber Forensics",
         ["Cyber Security Regulations and Roles of International Law",
          "The Indian Cyberspace and National Cyber Security Policy",
          "Historical background of Cyber Forensics",
          "Digital Forensics Science and Digital Evidence",
          "Forensics Analysis of Email",
          "Digital Forensics Lifecycle and Investigation",
          "Challenges in Computer Forensics"], None),
        (3, "UNIT III: Cybercrime on Mobile and Wireless Devices",
         ["Proliferation of Mobile and Wireless Devices",
          "Credit Card Frauds in Mobile Computing Era",
          "Security Challenges Posed by Mobile Devices",
          "Registry Settings for Mobile Devices",
          "Authentication Service Security",
          "Attacks on Mobile/Cell Phones",
          "Organizational Security Policies in Mobile Computing"], None),
        (4, "UNIT IV: Cyber Security – Organizational Implications",
         ["Cost of Cybercrimes and IPR Issues",
          "Web Threats for Organizations",
          "Security and Privacy Implications",
          "Social Media Marketing – Security Risks",
          "Social Computing and Associated Challenges"], None),
        (5, "UNIT V: Privacy Issues",
         ["Basic Data Privacy Concepts – Fundamental Concepts",
          "Data Privacy Attacks",
          "Data Linking and Profiling",
          "Privacy Policies and their Specifications",
          "Privacy Policy Languages",
          "Privacy in different domains – medical, financial"], None),
    ],

    # ── R22A0027: Statistical Inference and Stochastic Process ───────────
    "R22A0027": [
        (1, "UNIT I: Probability Theory",
         ["Random variables – discrete and continuous",
          "Probability distributions – Binomial, Poisson, Normal",
          "Mathematical expectation, Mean and Variance",
          "Moment generating functions", "Chebyshev's inequality"], None),
        (2, "UNIT II: Sampling Distributions",
         ["Sampling theory – large and small samples",
          "t-distribution, Chi-square distribution, F-distribution",
          "Estimation – point and interval estimation",
          "Properties of estimators – unbiasedness, consistency, efficiency"], None),
        (3, "UNIT III: Testing of Hypotheses",
         ["Null and Alternative Hypothesis",
          "Type I and Type II errors",
          "Tests of significance – Z-test, t-test, Chi-square test",
          "ANOVA – one way and two way"], None),
        (4, "UNIT IV: Correlation and Regression",
         ["Correlation – Karl Pearson's coefficient",
          "Rank correlation – Spearman's formula",
          "Linear regression – simple and multiple",
          "Method of least squares",
          "Multiple and partial correlation"], None),
        (5, "UNIT V: Stochastic Processes",
         ["Introduction to Stochastic Processes",
          "Classification of stochastic processes",
          "Markov Chains – definition and properties",
          "Transition probability matrices",
          "Steady state probabilities",
          "Poisson processes"], None),
    ],

    # ── R22A0504: Database Management Systems ─────────────────────────────
    "R22A0504": [
        (1, "UNIT I: Introduction to DBMS",
         ["Database concepts and applications",
          "Database Management System vs File System",
          "Database architecture – schemas, instances",
          "Database languages – DDL, DML, DCL",
          "Entity-Relationship Model – entities, attributes, relationships, ER diagrams"], None),
        (2, "UNIT II: Relational Model",
         ["Relational model concepts – tables, tuples, attributes",
          "Relational algebra – select, project, join, union, intersection, difference",
          "Relational calculus – tuple and domain",
          "SQL – DDL commands (CREATE, ALTER, DROP)",
          "SQL – DML commands (SELECT, INSERT, UPDATE, DELETE)",
          "Joins, subqueries, views, aggregation, group by, having"], None),
        (3, "UNIT III: Normalization",
         ["Functional dependencies",
          "Decomposition and normal forms – 1NF, 2NF, 3NF, BCNF",
          "Lossless join and dependency preserving decompositions",
          "Multi-valued dependencies and 4NF"], None),
        (4, "UNIT IV: Transaction Management",
         ["Transaction concepts – ACID properties",
          "Concurrency control – locking protocols, two-phase locking",
          "Deadlock detection and prevention",
          "Recovery techniques – log-based, shadow paging",
          "Database security and authorization"], None),
        (5, "UNIT V: File Organization and Indexing",
         ["File organization techniques",
          "Indexing – primary, secondary, clustering indexes",
          "B-Trees and B+ Trees",
          "Hashing techniques – static and dynamic",
          "Query processing and optimization"], None),
    ],

    # ── R22A6617: Design and Analysis of Algorithms ───────────────────────
    "R22A6617": [
        (1, "UNIT I: Introduction and Divide-and-Conquer",
         ["Algorithm design and analysis basics",
          "Asymptotic notations – O, Ω, Θ",
          "Recurrence relations and Master theorem",
          "Divide and conquer – merge sort, quick sort, binary search",
          "Strassen's matrix multiplication"], None),
        (2, "UNIT II: Greedy Algorithms",
         ["Greedy method – activity selection problem",
          "Fractional knapsack problem",
          "Job sequencing with deadlines",
          "Huffman coding",
          "Minimum spanning tree – Kruskal's and Prim's algorithms",
          "Shortest path – Dijkstra's algorithm"], None),
        (3, "UNIT III: Dynamic Programming",
         ["Principle of optimality",
          "0/1 Knapsack problem",
          "Matrix chain multiplication",
          "Longest common subsequence",
          "All pairs shortest paths – Floyd-Warshall algorithm",
          "Traveling salesman problem (DP approach)"], None),
        (4, "UNIT IV: Backtracking and Branch-and-Bound",
         ["Backtracking methodology",
          "N-Queens problem", "Graph coloring",
          "Hamiltonian cycles",
          "Branch and Bound – LIFO and FIFO",
          "0/1 Knapsack using branch and bound"], None),
        (5, "UNIT V: NP-Completeness",
         ["P and NP class problems",
          "NP-completeness and reducibility",
          "Cook's theorem",
          "NP-complete problems – SAT, Clique, Vertex Cover",
          "Approximation algorithms",
          "Randomized algorithms overview"], None),
    ],

    # ── R22A0512: Computer Networks ───────────────────────────────────────
    "R22A0512": [
        (1, "UNIT I: Introduction and Physical Layer",
         ["Network types and topologies",
          "OSI reference model – 7 layers",
          "TCP/IP model",
          "Transmission media – wired and wireless",
          "Signal encoding – digital and analog",
          "Multiplexing – FDM, TDM, WDM"], None),
        (2, "UNIT II: Data Link Layer",
         ["Framing methods", "Error detection – CRC, Hamming code",
          "Error correction",
          "Flow control – stop and wait, sliding window",
          "Data Link protocols – HDLC, PPP",
          "MAC protocols – ALOHA, CSMA, CSMA/CD, CSMA/CA",
          "Ethernet, Wi-Fi (802.11)"], None),
        (3, "UNIT III: Network Layer",
         ["Network layer services", "Routing algorithms – distance vector, link state",
          "IP addressing – IPv4 and IPv6",
          "Subnetting and CIDR",
          "Routing protocols – RIP, OSPF, BGP",
          "Network Address Translation (NAT)",
          "ICMP, ARP, RARP"], None),
        (4, "UNIT IV: Transport Layer",
         ["Transport layer services", "UDP – connectionless protocol",
          "TCP – connection-oriented protocol",
          "TCP segment structure",
          "Connection establishment (3-way handshake) and termination",
          "TCP flow control and congestion control",
          "Socket programming basics"], None),
        (5, "UNIT V: Application Layer",
         ["DNS – Domain Name System",
          "HTTP and HTTPS", "FTP and SMTP",
          "POP3 and IMAP", "DHCP",
          "Network security overview – SSL/TLS",
          "Network management – SNMP"], None),
    ],

    # ── R22A0517: Big Data Analytics ─────────────────────────────────────
    "R22A0517": [
        (1, "UNIT I: Introduction to Big Data",
         ["Characteristics of Big Data – Volume, Velocity, Variety, Veracity, Value",
          "Big Data challenges and opportunities",
          "Big Data ecosystem overview",
          "Hadoop architecture – HDFS and MapReduce",
          "HDFS operations", "YARN architecture"], None),
        (2, "UNIT II: MapReduce Programming",
         ["MapReduce paradigm – Map and Reduce phases",
          "MapReduce job lifecycle",
          "MapReduce algorithms – word count, sorting, join",
          "Combiners and Partitioners",
          "Introduction to Pig Latin",
          "Introduction to Hive – HQL"], None),
        (3, "UNIT III: NoSQL Databases",
         ["NoSQL vs Relational databases",
          "Types of NoSQL – document, key-value, column-family, graph",
          "MongoDB – CRUD operations",
          "Cassandra architecture and data model",
          "HBase – architecture and operations",
          "CAP theorem and eventual consistency"], None),
        (4, "UNIT IV: Spark and Real-time Analytics",
         ["Apache Spark – architecture and RDDs",
          "Spark transformations and actions",
          "Spark SQL and DataFrames",
          "Spark Streaming for real-time processing",
          "Kafka – publish-subscribe messaging"],  None),
        (5, "UNIT V: Data Visualization and Machine Learning at Scale",
         ["Data visualization tools – Tableau, Power BI basics",
          "Python visualization – Matplotlib, Seaborn",
          "MLlib in Apache Spark",
          "Scalable ML algorithms",
          "Case studies – recommendation systems, fraud detection"], None),
    ],

    # ── R22A0513: Full Stack Development ──────────────────────────────────
    "R22A0513": [
        (1, "UNIT I: HTML5 and CSS3",
         ["HTML5 – semantic elements, forms, media",
          "CSS3 – selectors, box model, flexbox, grid",
          "Responsive design and media queries",
          "Bootstrap framework basics"], None),
        (2, "UNIT II: JavaScript and React",
         ["JavaScript – ES6+ features, functions, DOM manipulation",
          "Asynchronous JS – callbacks, promises, async/await",
          "React.js – components, props, state",
          "Hooks – useState, useEffect, useContext",
          "React Router for SPA navigation"], None),
        (3, "UNIT III: Backend Development with Node.js",
         ["Node.js – event loop, modules, npm",
          "Express.js – routing, middleware",
          "REST API design principles",
          "Authentication – JWT, sessions, OAuth"],  None),
        (4, "UNIT IV: Database Integration",
         ["SQL integration with Node.js – PostgreSQL",
          "MongoDB with Mongoose ODM",
          "CRUD operations via API",
          "Data validation and error handling",
          "File uploads and cloud storage"], None),
        (5, "UNIT V: Deployment and DevOps",
         ["Version control with Git and GitHub",
          "Docker basics – containers and images",
          "CI/CD pipelines",
          "Cloud deployment – AWS, GCP, Heroku",
          "Performance optimization and security best practices"], None),
    ],

    # ── R22A6604: Knowledge Representation and Reasoning ─────────────────
    "R22A6604": [
        (1, "UNIT I: Knowledge Representation",
         ["Need for knowledge representation", "Properties of good KR systems",
          "Propositional logic and predicate logic",
          "Semantic networks and frames",
          "Scripts and conceptual graphs"], None),
        (2, "UNIT II: Rule-Based Systems",
         ["Production systems",
          "Forward and backward chaining",
          "Conflict resolution strategies",
          "Expert system shells – CLIPS, JESS overview"], None),
        (3, "UNIT III: Ontologies and Description Logics",
         ["Introduction to ontologies", "OWL – Web Ontology Language",
          "Description logics – ALC, SHOIN",
          "Reasoning with ontologies",
          "Semantic Web and Linked Data"], None),
        (4, "UNIT IV: Uncertain and Non-monotonic Reasoning",
         ["Probability and Bayesian reasoning",
          "Fuzzy logic and fuzzy sets",
          "Non-monotonic reasoning – closed world assumption",
          "Default logic", "Circumscription"], None),
        (5, "UNIT V: Reasoning under Constraints",
         ["Constraint satisfaction problems",
          "Arc consistency and backtracking",
          "Temporal reasoning and planning",
          "Case-based reasoning",
          "Applications – diagnosis, scheduling"], None),
    ],

    # ── R22A0561: Computer Organization and Architecture ─────────────────
    "R22A0561": [
        (1, "UNIT I: Data Representation and Arithmetic",
         ["Number systems – binary, octal, hexadecimal",
          "Signed number representations – 2's complement",
          "Floating point representation (IEEE 754)",
          "Integer addition, subtraction, multiplication, division algorithms",
          "Booth's algorithm"], None),
        (2, "UNIT II: Instruction Set Architecture",
         ["Instruction formats and types",
          "Addressing modes",
          "Assembly language basics",
          "Program flow control – branches, subroutines",
          "RISC vs CISC architectures"], None),
        (3, "UNIT III: Processor Design",
         ["CPU organization – ALU, control unit, registers",
          "Single-cycle and multi-cycle datapath",
          "Hardwired and microprogrammed control",
          "Pipelining – stages, hazards, stalls",
          "Pipeline performance"], None),
        (4, "UNIT IV: Memory Hierarchy",
         ["Cache memory – mapping techniques (direct, set-associative, fully associative)",
          "Cache replacement policies",
          "Virtual memory – paging and segmentation",
          "TLB and page table structures",
          "Memory technologies – DRAM, SRAM"], None),
        (5, "UNIT V: I/O and Parallel Architecture",
         ["I/O organization – polling, interrupts, DMA",
          "I/O interfaces – USB, PCI, SATA",
          "Bus architecture and arbitration",
          "Multiprocessor systems",
          "Flynn's taxonomy – SIMD, MIMD"], None),
    ],
}

# ─────────────────────────────────────────────────────────────────────────────
# LAB EXPERIMENTS
# ─────────────────────────────────────────────────────────────────────────────

LAB_EXPERIMENTS = {
    # ── R22A0583: Data Structures Lab ────────────────────────────────────
    "R22A0583": [
        (1, "Python Classes and Objects", "Implement class Flower with instance variables (str, int, float) with getter/setter methods"),
        (2, "Inheritance Hierarchy", "Develop inheritance hierarchy based on Polygon class with Triangle, Quadrilateral, Pentagon"),
        (3, "Method Overloading and Overriding", "Write Python programs to illustrate method overloading and overriding"),
        (4, "Python Comprehensions", "Illustrate List, Dictionary, Set and Generator Comprehensions"),
        (5, "Combinations Generation", "Generate combinations of n distinct objects from a list"),
        (6, "Searching Algorithms", "Write programs for Linear Search and Binary Search"),
        (7, "Sorting I", "Implement Bubble Sort and Selection Sort"),
        (8, "Sorting II", "Implement Merge Sort and Quick Sort"),
        (9, "Stacks and Queues", "Implement Stacks and Queues using Python"),
        (10, "Singly Linked List", "Implement Singly Linked List with all operations"),
        (11, "Doubly Linked List", "Implement Doubly Linked List with all operations"),
        (12, "Binary Search Tree", "Implement Binary Search Tree with insert, delete, search, traversals"),
    ],
    # ── R22A0587: Operating Systems Lab ──────────────────────────────────
    "R22A0587": [
        (1, "Linux Utilities", "Practice File handling utilities, Process utilities, Disk utilities, Networking commands, Filters, Text processing utilities"),
        (2, "Shell Scripting", "Shell script to check file/directory arguments and report number of lines"),
        (3, "CPU Scheduling", "Simulate FCFS, SJF, Round Robin, Priority scheduling algorithms"),
        (4, "Banker's Algorithm", "Simulate Banker's Algorithm for Deadlock Avoidance and Prevention"),
        (5, "Process Synchronization", "Implement Dining Philosophers problem and Producer-Consumer using Semaphores"),
        (6, "Signal Handling", "Implement kill(), raise(), sleep(), alarm(), pause(), abort() and unnamed pipes"),
        (7, "IPC with Named Pipes", "Communication between processes using named pipes (FIFO) and message queues"),
        (8, "Shared Memory", "Implement two-process communication using Shared Memory"),
        (9, "Page Replacement", "Simulate FIFO, LRU, and Optimal page replacement algorithms"),
        (10, "File System Calls", "Program to report file type, links, access time, and permissions"),
        (11, "UNIX System Calls", "Implement cat, ls, Scanning Directories; create child process"),
        (12, "Disk Scheduling", "Simulate FCFS, SCAN, and C-SCAN disk scheduling algorithms"),
    ],
    # ── R22A6681: Machine Learning Lab ───────────────────────────────────
    "R22A6681": [
        (1, "Data Preprocessing", "Load and preprocess dataset – handling missing values, encoding, scaling"),
        (2, "Linear Regression", "Implement Simple and Multiple Linear Regression from scratch"),
        (3, "Logistic Regression", "Implement Logistic Regression for binary classification"),
        (4, "KNN Classifier", "Implement K-Nearest Neighbors and tune K using cross-validation"),
        (5, "Naive Bayes", "Implement Naive Bayes classifier for text classification"),
        (6, "Decision Tree", "Implement Decision Tree classifier and visualize the tree"),
        (7, "K-means Clustering", "Implement K-means clustering and determine optimal K using elbow method"),
        (8, "SVM", "Implement Support Vector Machine with different kernels"),
        (9, "PCA", "Implement Principal Component Analysis for dimensionality reduction"),
        (10, "Ensemble Methods", "Implement Random Forest, AdaBoost and compare performance"),
        (11, "Neural Network", "Implement a multi-layer neural network using Keras/TensorFlow"),
        (12, "ML Project", "End-to-end ML project – data collection, EDA, model building, evaluation"),
    ],
    # ── R22A6682: NLP Lab ────────────────────────────────────────────────
    "R22A6682": [
        (1, "LSI and SVD", "Implement Latent Semantic Indexing on British National Corpus with SVD"),
        (2, "Named Entity Recognition", "Use Stanford NER to extract entities from documents"),
        (3, "TF-IDF Computation", "Calculate term frequency and inverse document frequency for a corpus"),
        (4, "Lucene Indexing", "Use Lucene to index documents and fire queries"),
        (5, "N-gram Retrieval", "Generate character 5-grams, create log-log plot, test Zipf's law"),
        (6, "Optimal Binary Search Tree", "Organize optimal BST for dictionary search simulation"),
        (7, "POS Tagging", "Use Stanford Part-of-Speech Tagger on a suitable corpus"),
        (8, "Text Classification", "Classify sentences based on spatial/non-spatial preposition sense"),
        (9, "Semantic Similarity", "Identify semantically similar question pairs using supervised learning"),
        (10, "Porter Stemmer", "Generate vocabulary, run Porter Stemmer, analyze equivalent term sets"),
    ],
    # ── R22A0584: DBMS Lab ────────────────────────────────────────────────
    "R22A0584": [
        (1, "DDL Commands", "Practice CREATE TABLE, ALTER TABLE, DROP TABLE with constraints"),
        (2, "DML Commands", "Practice INSERT, SELECT, UPDATE, DELETE with WHERE clauses"),
        (3, "SQL Joins", "Implement INNER JOIN, LEFT JOIN, RIGHT JOIN, FULL OUTER JOIN"),
        (4, "Aggregate Functions", "Use COUNT, SUM, AVG, MAX, MIN with GROUP BY and HAVING"),
        (5, "Subqueries", "Write correlated and non-correlated subqueries"),
        (6, "Views and Indexes", "Create and manage views; create primary, secondary indexes"),
        (7, "Stored Procedures", "Create and execute stored procedures with parameters"),
        (8, "Triggers", "Implement BEFORE and AFTER triggers for data validation"),
        (9, "Transactions", "Practice COMMIT, ROLLBACK, SAVEPOINT for transaction management"),
        (10, "PL/SQL Programs", "Write PL/SQL programs for cursors, exception handling"),
        (11, "NoSQL with MongoDB", "CRUD operations in MongoDB – insert, find, update, delete"),
        (12, "Database Normalization", "Normalize a given unnormalized relation to BCNF"),
    ],
    # ── R22A0581: PPS Lab ────────────────────────────────────────────────
    "R22A0581": [
        (1, "Operators Practice", "Print results of all C operators; data type conversions"),
        (2, "Simple Numeric Problems", "Max/min of three numbers, simple/compound interest, class awards"),
        (3, "Expression Evaluation", "Ball drop time, calculator using switch, factorial, palindrome"),
        (4, "Arrays and Functions", "Matrix addition/multiplication, transpose, recursive functions"),
        (5, "Pointers", "Read/display array elements using pointers; reverse using pointer"),
        (6, "Strings", "Insert sub-string, delete n characters, palindrome check, character search"),
        (7, "Structures", "Implement Book and Student structures; calculate percentage using structures"),
        (8, "Files I", "Display file contents, copy one file to another, count character occurrences"),
        (9, "Files II", "Merge two files into a third file"),
        (10, "Miscellaneous Programs", "Menu-driven program for smallest/largest/sum/average; pyramid patterns"),
        (11, "Practice Programs", "Additional programs for recursion, GCD, number theory"),
        (12, "Mini Project", "Complete a small project integrating all concepts"),
    ],
    # ── R22A0585: SE Lab ─────────────────────────────────────────────────
    "R22A0585": [
        (1, "Requirements Analysis", "Develop SRS (Software Requirements Specification) for a given problem"),
        (2, "DFD Creation", "Create Level-0 and Level-1 Data Flow Diagrams"),
        (3, "UML Use Case Diagrams", "Draw use case diagrams for a given system"),
        (4, "UML Class Diagrams", "Create class diagrams with relationships"),
        (5, "Sequence Diagrams", "Draw interaction diagrams – sequence and collaboration"),
        (6, "Activity and State Diagrams", "Create activity diagrams and state transition diagrams"),
        (7, "Design Patterns", "Implement Singleton, Factory, Observer design patterns"),
        (8, "Unit Testing", "Write unit test cases using JUnit/PyTest"),
        (9, "White-box Testing", "Implement basis path testing and cyclomatic complexity"),
        (10, "Black-box Testing", "Implement equivalence class testing and boundary value analysis"),
        (11, "Version Control", "Practice Git – clone, commit, branch, merge, conflict resolution"),
        (12, "Project Presentation", "Present a complete software project with documentation"),
    ],
}

# ─────────────────────────────────────────────────────────────────────────────
# TEXTBOOKS
# ─────────────────────────────────────────────────────────────────────────────

TEXTBOOKS = {
    "R22A6605": [  # Deep Learning
        ("textbook", 1, "Deep Learning", "Ian Goodfellow, Yoshua Bengio, Aaron Courville", "MIT Press", "1st Edition", None),
        ("textbook", 2, "Neural Networks and Deep Learning", "Michael Nielsen", "Determination Press", "2015", None),
        ("reference", 1, "Pattern Recognition and Machine Learning", "Christopher M. Bishop", "Springer", "2006", None),
        ("reference", 2, "Deep Learning with Python", "Francois Chollet", "Manning Publications", "2nd Edition", None),
    ],
    "R22A6603": [  # NLP
        ("textbook", 1, "Speech and Language Processing", "Daniel Jurafsky & James H. Martin", "Pearson", "3rd Edition", None),
        ("textbook", 2, "Multilingual Natural Language Processing Applications", "Daniel M. Bikel and Imed Zitouni", "Pearson Publication", "1st Edition", None),
        ("reference", 1, "Natural Language Processing and Information Retrieval", "Tanvier Siddiqui, U.S. Tiwary", None, None, None),
        ("reference", 2, "Foundations of Statistical Natural Language Processing", "Christopher Manning, Hinrich Schütze", "MIT Press", "1999", None),
    ],
    "R22A6201": [  # Cyber Security
        ("textbook", 1, "Cyber Security Understanding Cyber Crimes, Computer Forensics and Legal Perspectives", "Nina Godbole and Sunit Belpure", "Wiley", None, None),
        ("textbook", 2, "Computer and Cyber Security: Principles, Algorithm, Applications, and Perspectives", "B.B. Gupta, D.P. Agrawal, Haoxiang Wang", "CRC Press", "2018", None),
        ("reference", 1, "Cyber Security Essentials", "James Graham, Richard Howard and Ryan Otson", "CRC Press", None, None),
        ("reference", 2, "Introduction to Cyber Security", "Chwan-Hwa Wu, J. David Irwin", "CRC Press", None, None),
    ],
    "R22A6602": [  # Machine Learning
        ("textbook", 1, "Pattern Recognition and Machine Learning", "Christopher M. Bishop", "Springer", "2006", None),
        ("textbook", 2, "Machine Learning: A Probabilistic Perspective", "Kevin Murphy", "MIT Press", "2012", None),
        ("reference", 1, "Hands-On Machine Learning with Scikit-Learn, Keras, and TensorFlow", "Aurélien Géron", "O'Reilly", "2nd Edition", None),
        ("reference", 2, "The Elements of Statistical Learning", "Hastie, Tibshirani, Friedman", "Springer", "2nd Edition", None),
    ],
    "R22A0023": [  # Maths I
        ("textbook", 1, "Higher Engineering Mathematics", "B V Ramana", "Tata McGraw Hill", "Latest Edition", None),
        ("textbook", 2, "Higher Engineering Mathematics", "B.S. Grewal", "Khanna Publishers", "Latest Edition", None),
        ("reference", 1, "Advanced Engineering Mathematics", "R.K Jain & S R K Iyenger", "Narosa Publishers", None, None),
        ("reference", 2, "Ordinary and Partial Differential Equations", "M.D. Raisinghania", "S.Chand Publishers", None, None),
    ],
    "R22A0501": [  # PPS
        ("textbook", 1, "Problem solving and Program Design in C", "Jeri R. Hanly and Elliot B. Koffman", "Pearson", "7th Edition", None),
        ("textbook", 2, "Mastering C", "K.R. Venugopal, S R Prasad", "Tata McGraw-Hill Education", None, None),
        ("reference", 1, "The C Programming Language", "Brian W. Kernighan and Dennis M. Ritchie", "PHI", None, None),
        ("reference", 2, "Let Us C", "Yashavant Kanetkar", "BPB", "18th Edition", None),
    ],
    "R22A0504": [  # DBMS
        ("textbook", 1, "Database System Concepts", "Silberschatz, Korth, Sudarshan", "McGraw Hill", "7th Edition", None),
        ("textbook", 2, "Fundamentals of Database Systems", "Elmasri and Navathe", "Pearson", "7th Edition", None),
        ("reference", 1, "Database Management Systems", "Ramakrishnan, Gehrke", "McGraw Hill", "3rd Edition", None),
    ],
    "R22A6601": [  # Artificial Intelligence
        ("textbook", 1, "Artificial Intelligence: A Modern Approach", "Stuart Russell, Peter Norvig", "Pearson", "4th Edition", None),
        ("textbook", 2, "Artificial Intelligence", "Rich, Knight, Nair", "Tata McGraw Hill", "3rd Edition", None),
        ("reference", 1, "Introduction to Artificial Intelligence", "Eugene Charniak, Drew McDermott", "Addison-Wesley", None, None),
    ],
    "R22A0509": [  # Operating Systems
        ("textbook", 1, "Operating System Principles", "Abraham Silberschatz, Peter B. Galvin, Greg Gagne", "John Wiley", "7th Edition", None),
        ("textbook", 2, "Beginning Linux Programming", "Neil Mathew, Richard Stones", "Wiley", "4th Edition", None),
        ("reference", 1, "Operating Systems – Internals and Design Principles", "William Stallings", "Pearson Education", "5th Edition", None),
        ("reference", 2, "Modern Operating Systems", "Andrew S. Tanenbaum", "Pearson/PHI", "2nd Edition", None),
    ],
    "R22A0512": [  # Computer Networks
        ("textbook", 1, "Computer Networks", "Andrew S. Tanenbaum, David J. Wetherall", "Prentice Hall", "5th Edition", None),
        ("textbook", 2, "Data Communications and Networking", "Behrouz A. Forouzan", "Tata McGraw-Hill", "5th Edition", None),
        ("reference", 1, "Computer Networking: A Top-Down Approach", "Kurose, Ross", "Pearson", "7th Edition", None),
    ],
}

# ─────────────────────────────────────────────────────────────────────────────
# COURSE OUTCOMES
# ─────────────────────────────────────────────────────────────────────────────

COURSE_OUTCOMES = {
    "R22A6605": [  # Deep Learning
        (1, "Design and train deep neural networks for classification and regression tasks"),
        (2, "Build and optimize CNN architectures for computer vision applications"),
        (3, "Implement RNN and LSTM models for sequence modeling tasks"),
        (4, "Apply attention mechanisms and transformer models for NLP tasks"),
        (5, "Develop and evaluate generative models including GANs and VAEs"),
    ],
    "R22A6603": [  # NLP
        (1, "Show sensitivity to linguistic phenomena and model them with formal grammars"),
        (2, "Understand and carry out experimental methodology for training and evaluating NLP systems"),
        (3, "Manipulate probabilities and construct statistical models over strings and trees"),
        (4, "Estimate parameters using supervised and unsupervised training methods"),
        (5, "Design, implement and analyze NLP algorithms and language modeling techniques"),
    ],
    "R22A6201": [  # Cyber Security
        (1, "Analyze and evaluate the cyber security needs of an organization"),
        (2, "Understand Cyber Security Regulations and Roles of International Law"),
        (3, "Design and develop security architecture for an organization"),
        (4, "Understand fundamental concepts of data privacy attacks and prevention"),
    ],
    "R22A6602": [  # Machine Learning
        (1, "Apply supervised learning algorithms to solve real-world classification and regression problems"),
        (2, "Implement and evaluate unsupervised learning methods for clustering and dimensionality reduction"),
        (3, "Build ensemble models and neural network classifiers for complex datasets"),
        (4, "Perform feature engineering, model selection, and hyperparameter tuning"),
        (5, "Deploy machine learning models and interpret results for decision making"),
    ],
    "R22A6601": [  # Artificial Intelligence
        (1, "Formulate AI problems in terms of state spaces and apply appropriate search strategies"),
        (2, "Represent knowledge using logic, semantic networks, and frames for AI systems"),
        (3, "Apply probabilistic and fuzzy reasoning techniques for uncertain knowledge"),
        (4, "Implement machine learning approaches for AI applications"),
        (5, "Evaluate AI systems for real-world applications in NLP, vision, and expert systems"),
    ],
    "R22A0504": [  # DBMS
        (1, "Design Entity-Relationship models and convert to relational schema"),
        (2, "Write efficient SQL queries using DDL, DML, joins, subqueries, and aggregate functions"),
        (3, "Apply normalization techniques to achieve BCNF"),
        (4, "Implement transaction management with concurrency control and recovery"),
        (5, "Design and use file organization, indexing structures for efficient data retrieval"),
    ],
    "R22A0503": [  # Data Structures
        (1, "Analyze and implement linear data structures – stacks, queues, linked lists"),
        (2, "Implement tree structures including BST, AVL trees, and heaps"),
        (3, "Apply graph algorithms for traversal, shortest path, and minimum spanning tree"),
        (4, "Analyze and implement sorting and searching algorithms with time complexity analysis"),
        (5, "Select appropriate data structures for given problem requirements"),
    ],
    "R22A0501": [  # PPS
        (1, "Write algorithms and draw flowcharts for solving problems"),
        (2, "Convert algorithms to C programs using proper programming constructs"),
        (3, "Decompose problems into functions and develop modular, reusable code"),
        (4, "Use arrays, pointers, strings, and structures to write C programs"),
        (5, "Implement file handling operations to read, write, and process data from files"),
    ],
    "R22A0023": [  # Mathematics I
        (1, "Analyze the solution of the system of linear equations and find Eigen values and Eigen vectors"),
        (2, "Reduce the quadratic form to canonical form using orthogonal transformations"),
        (3, "Find the extreme values of functions of two variables with/without constraints"),
        (4, "Solve first order, first degree differential equations and their applications"),
        (5, "Solve higher order differential equations using standard methods"),
    ],
    "R22A0512": [  # Computer Networks
        (1, "Explain the OSI and TCP/IP reference models and their protocol layers"),
        (2, "Implement data link layer protocols and analyze MAC layer protocols"),
        (3, "Design and configure IP addressing with subnetting and routing protocols"),
        (4, "Analyze TCP and UDP transport layer services and implement socket programs"),
        (5, "Describe application layer protocols and basic network security concepts"),
    ],
}

# ─────────────────────────────────────────────────────────────────────────────
# CI BLOCK INFRASTRUCTURE (Rooms / Labs to seed)
# ─────────────────────────────────────────────────────────────────────────────

CI_BLOCK_ROOMS = [
    # (room_number, building, floor, room_type_note)
    # Ground Floor
    {"room_number": "4001", "building": "CI Block", "floor": "Ground Floor", "status": "active"},
    {"room_number": "4002", "building": "CI Block", "floor": "Ground Floor", "status": "active"},  # Lab 1
    {"room_number": "4004", "building": "CI Block", "floor": "Ground Floor", "status": "active"},  # Lab 2
    {"room_number": "4005", "building": "CI Block", "floor": "Ground Floor", "status": "active"},  # HOD Room
    # First Floor
    {"room_number": "4101", "building": "CI Block", "floor": "First Floor", "status": "active"},   # II-AIDS
    {"room_number": "4102", "building": "CI Block", "floor": "First Floor", "status": "active"},   # Lab 3
    {"room_number": "4106", "building": "CI Block", "floor": "First Floor", "status": "active"},   # CI Staff Room
    {"room_number": "4108", "building": "CI Block", "floor": "First Floor", "status": "active"},   # II CSE AIML-A
    {"room_number": "4109", "building": "CI Block", "floor": "First Floor", "status": "active"},   # II CSE AIML-B
    {"room_number": "4112", "building": "CI Block", "floor": "First Floor", "status": "active"},   # II CSE AIML-C
    {"room_number": "4113", "building": "CI Block", "floor": "First Floor", "status": "active"},   # II AIML
    {"room_number": "4114", "building": "CI Block", "floor": "First Floor", "status": "active"},   # III CSE-AIML
    # IV Year rooms (already seeded earlier, ensure they exist)
    {"room_number": "4210", "building": "CI Block", "floor": "Second Floor", "status": "active"},  # IV-A
    {"room_number": "4211", "building": "CI Block", "floor": "Second Floor", "status": "active"},  # IV-B
    {"room_number": "4213", "building": "CI Block", "floor": "Second Floor", "status": "active"},  # IV-C
    {"room_number": "4214", "building": "CI Block", "floor": "Second Floor", "status": "active"},  # IV-D
    {"room_number": "4215", "building": "CI Block", "floor": "Second Floor", "status": "active"},  # IV-E
]

# ─────────────────────────────────────────────────────────────────────────────
# Main seeding logic
# ─────────────────────────────────────────────────────────────────────────────

async def seed(session: AsyncSession):
    utcnow = datetime.now(timezone.utc).replace(tzinfo=None)
    print("=" * 70)
    print("SEEDING R22 CURRICULUM DATA")
    print("=" * 70)

    # ── 1. Regulation ──────────────────────────────────────────────────────
    print("\n[1/8] Seeding Regulation...")
    await session.execute(text("""
        INSERT INTO regulations (id, code, name, institution_id, effective_year, total_credits,
                                  min_attendance_pct, condonation_min_pct, duration_years, max_years,
                                  grading_scale, min_cgpa, program, created_at)
        VALUES (:id, :code, :name, :institution_id, :effective_year, :total_credits,
                :min_attendance_pct, :condonation_min_pct, :duration_years, :max_years,
                CAST(:grading_scale AS json), :min_cgpa, :program, :created_at)
        ON CONFLICT (code) DO UPDATE
            SET name = EXCLUDED.name,
                effective_year = EXCLUDED.effective_year,
                total_credits = EXCLUDED.total_credits,
                min_attendance_pct = EXCLUDED.min_attendance_pct,
                min_cgpa = EXCLUDED.min_cgpa
    """), {
        "id": REGULATION["id"],
        "code": REGULATION["code"],
        "name": REGULATION["name"],
        "institution_id": REGULATION["institution_id"],
        "effective_year": REGULATION["effective_year"],
        "total_credits": REGULATION["total_credits"],
        "min_attendance_pct": REGULATION["min_attendance_pct"],
        "condonation_min_pct": REGULATION["condonation_min_pct"],
        "duration_years": REGULATION["duration_years"],
        "max_years": REGULATION["max_years"],
        "grading_scale": str(REGULATION["grading_scale"]).replace("'", '"'),
        "min_cgpa": REGULATION["min_cgpa"],
        "program": REGULATION["program"],
        "created_at": utcnow,
    })
    await session.commit()
    print("   ✓ R22 Regulation seeded")

    # ── 2. Courses ─────────────────────────────────────────────────────────
    print("\n[2/8] Seeding Courses (R22 official codes)...")
    dept_id = "dept_ci_001"
    count = 0
    for (code, name, short_name, year, sem, sem_num, stype, L, T, P, credits,
         int_marks, ext_marks, mandatory_nc, is_elective, pool) in COURSES_ALL_SEMESTERS:
        await session.execute(text("""
            INSERT INTO courses (code, institution_id, name, short_name, department_id, credits, created_at, updated_at)
            VALUES (:code, :institution_id, :name, :short_name, :department_id, :credits, :now, :now)
            ON CONFLICT (code) DO UPDATE
                SET name = EXCLUDED.name,
                    short_name = EXCLUDED.short_name,
                    credits = EXCLUDED.credits
        """), {
            "code": code, "institution_id": INSTITUTION_ID, "name": name,
            "short_name": short_name, "department_id": dept_id,
            "credits": max(1, int(credits) if credits == int(credits) else int(credits)),
            "now": utcnow,
        })
        count += 1
    await session.commit()
    print(f"   ✓ {count} courses upserted")

    # ── 3. Subject Syllabi (extended metadata) ─────────────────────────────
    print("\n[3/8] Seeding Subject Syllabi (L/T/P/C, marks, type)...")
    count = 0
    for (code, name, short_name, year, sem, sem_num, stype, L, T, P, credits,
         int_marks, ext_marks, mandatory_nc, is_elective, pool) in COURSES_ALL_SEMESTERS:
        sid = str(uuid.uuid4())
        await session.execute(text("""
            INSERT INTO subject_syllabi (id, course_code, regulation_id, subject_type, year, semester,
                semester_number, lectures_per_week, tutorials_per_week, practicals_per_week, credits,
                max_marks_internal, max_marks_external, is_mandatory_noncredit, is_elective,
                elective_pool, created_at, updated_at)
            VALUES (:id, :code, :reg_id, :stype, :year, :sem, :sem_num, :L, :T, :P, :credits,
                :int_m, :ext_m, :mandatory_nc, :is_elective, :pool, :now, :now)
            ON CONFLICT (course_code, regulation_id) DO UPDATE
                SET subject_type = EXCLUDED.subject_type,
                    year = EXCLUDED.year, semester = EXCLUDED.semester,
                    semester_number = EXCLUDED.semester_number,
                    lectures_per_week = EXCLUDED.lectures_per_week,
                    tutorials_per_week = EXCLUDED.tutorials_per_week,
                    practicals_per_week = EXCLUDED.practicals_per_week,
                    credits = EXCLUDED.credits,
                    max_marks_internal = EXCLUDED.max_marks_internal,
                    max_marks_external = EXCLUDED.max_marks_external,
                    is_mandatory_noncredit = EXCLUDED.is_mandatory_noncredit,
                    is_elective = EXCLUDED.is_elective,
                    elective_pool = EXCLUDED.elective_pool,
                    updated_at = EXCLUDED.updated_at
        """), {
            "id": sid, "code": code, "reg_id": REGULATION_ID,
            "stype": stype, "year": year, "sem": sem, "sem_num": sem_num,
            "L": L, "T": T, "P": P, "credits": credits,
            "int_m": int_marks, "ext_m": ext_marks,
            "mandatory_nc": mandatory_nc, "is_elective": is_elective,
            "pool": pool, "now": utcnow,
        })
        count += 1
    await session.commit()
    print(f"   ✓ {count} subject syllabi upserted")

    # ── 4. Syllabus Units ──────────────────────────────────────────────────
    print("\n[4/8] Seeding Syllabus Units (unit-level topics)...")
    count = 0
    for course_code, units in SYLLABUS_UNITS.items():
        for (unit_num, title, topics, hours) in units:
            uid = str(uuid.uuid4())
            import json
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
                "hours": hours, "now": utcnow,
            })
            count += 1
    await session.commit()
    print(f"   ✓ {count} syllabus units seeded across {len(SYLLABUS_UNITS)} subjects")

    # ── 5. Lab Experiments ─────────────────────────────────────────────────
    print("\n[5/8] Seeding Lab Experiments (week-by-week)...")
    count = 0
    for course_code, experiments in LAB_EXPERIMENTS.items():
        # First delete existing for idempotency
        await session.execute(
            text("DELETE FROM lab_experiments WHERE course_code = :code AND regulation_id = :reg_id"),
            {"code": course_code, "reg_id": REGULATION_ID}
        )
        for (week, title, description) in experiments:
            eid = str(uuid.uuid4())
            await session.execute(text("""
                INSERT INTO lab_experiments (id, course_code, regulation_id, week_number, title, description, created_at)
                VALUES (:id, :code, :reg_id, :week, :title, :desc, :now)
            """), {
                "id": eid, "code": course_code, "reg_id": REGULATION_ID,
                "week": week, "title": title, "desc": description, "now": utcnow,
            })
            count += 1
    await session.commit()
    print(f"   ✓ {count} lab experiments seeded across {len(LAB_EXPERIMENTS)} lab courses")

    # ── 6. Textbooks ───────────────────────────────────────────────────────
    print("\n[6/8] Seeding Textbooks and References...")
    count = 0
    for course_code, books in TEXTBOOKS.items():
        await session.execute(
            text("DELETE FROM subject_textbooks WHERE course_code = :code AND regulation_id = :reg_id"),
            {"code": course_code, "reg_id": REGULATION_ID}
        )
        for (book_type, serial_num, title, authors, publisher, edition, url) in books:
            bid = str(uuid.uuid4())
            await session.execute(text("""
                INSERT INTO subject_textbooks (id, course_code, regulation_id, book_type, serial_number,
                    title, authors, publisher, edition, url, created_at)
                VALUES (:id, :code, :reg_id, :book_type, :serial_num, :title, :authors,
                        :publisher, :edition, :url, :now)
            """), {
                "id": bid, "code": course_code, "reg_id": REGULATION_ID,
                "book_type": book_type, "serial_num": serial_num,
                "title": title, "authors": authors, "publisher": publisher,
                "edition": edition, "url": url, "now": utcnow,
            })
            count += 1
    await session.commit()
    print(f"   ✓ {count} textbook/reference entries seeded")

    # ── 7. Course Outcomes ─────────────────────────────────────────────────
    print("\n[7/8] Seeding Course Outcomes (COs)...")
    count = 0
    for course_code, cos in COURSE_OUTCOMES.items():
        for (co_num, description) in cos:
            co_id = str(uuid.uuid4())
            await session.execute(text("""
                INSERT INTO course_outcomes (id, course_code, regulation_id, co_number, description, created_at)
                VALUES (:id, :code, :reg_id, :co_num, :desc, :now)
                ON CONFLICT (course_code, regulation_id, co_number) DO UPDATE
                    SET description = EXCLUDED.description
            """), {
                "id": co_id, "code": course_code, "reg_id": REGULATION_ID,
                "co_num": co_num, "desc": description, "now": utcnow,
            })
            count += 1
    await session.commit()
    print(f"   ✓ {count} course outcomes seeded across {len(COURSE_OUTCOMES)} subjects")

    # ── 8. CI Block Rooms ──────────────────────────────────────────────────
    print("\n[8/8] Seeding CI Block Infrastructure (rooms)...")
    count = 0
    for room_data in CI_BLOCK_ROOMS:
        room_id = f"room_{room_data['room_number']}"
        await session.execute(text("""
            INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, status, geofence_radius, created_at, updated_at)
            VALUES (:id, :institution_id, :department_id, :room_number, :building, :floor, :status, :geofence_radius, :now, :now)
            ON CONFLICT (id) DO UPDATE
                SET building = EXCLUDED.building,
                    floor = EXCLUDED.floor,
                    status = EXCLUDED.status,
                    updated_at = EXCLUDED.updated_at
        """), {
            "id": room_id, "institution_id": INSTITUTION_ID,
            "department_id": "dept_ci_001",
            "room_number": room_data["room_number"],
            "building": room_data["building"],
            "floor": room_data["floor"],
            "status": room_data["status"],
            "geofence_radius": 100,
            "now": utcnow,
        })
        count += 1
    await session.commit()
    print(f"   ✓ {count} CI Block rooms upserted")

    print("\n" + "=" * 70)
    print("✅ R22 CURRICULUM SEEDING COMPLETE!")
    print("=" * 70)
    print(f"\nSummary:")
    print(f"  • Regulation: R22 (effective 2022)")
    print(f"  • Courses: {len(COURSES_ALL_SEMESTERS)} subjects (all 8 semesters + electives)")
    print(f"  • Syllabus Units: {sum(len(v) for v in SYLLABUS_UNITS.values())} units across {len(SYLLABUS_UNITS)} subjects")
    print(f"  • Lab Experiments: {sum(len(v) for v in LAB_EXPERIMENTS.values())} experiments across {len(LAB_EXPERIMENTS)} lab courses")
    print(f"  • Textbooks/References: {sum(len(v) for v in TEXTBOOKS.values())} entries")
    print(f"  • Course Outcomes: {sum(len(v) for v in COURSE_OUTCOMES.values())} COs")
    print(f"  • Infrastructure: {len(CI_BLOCK_ROOMS)} CI Block rooms")
    print(f"\nStudents are CURRENTLY in: IV Year I Sem (Semester 7)")
    print(f"Completed semesters: 1 through 6")


async def main():
    engine = create_async_engine(DATABASE_URL, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await seed(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
