--
-- PostgreSQL database dump
--


-- Dumped from database version 16.15 (Homebrew)
-- Dumped by pg_dump version 16.15 (Homebrew)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: analytics; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA analytics;


--
-- Name: public; Type: SCHEMA; Schema: -; Owner: -
--

-- *not* creating schema, since initdb creates it


--
-- Name: SCHEMA public; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA public IS '';


--
-- Name: enforce_academic_term_lifecycle(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.enforce_academic_term_lifecycle() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE old_rank int; new_rank int;
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.status <> 'draft' THEN RAISE EXCEPTION 'ACADEMIC_TERM_DELETE_BLOCKED'; END IF;
    RETURN OLD;
  END IF;
  IF NEW.status IS DISTINCT FROM OLD.status THEN
    old_rank := CASE OLD.status WHEN 'draft' THEN 1 WHEN 'active' THEN 2 WHEN 'closing' THEN 3 WHEN 'archived' THEN 4 END;
    new_rank := CASE NEW.status WHEN 'draft' THEN 1 WHEN 'active' THEN 2 WHEN 'closing' THEN 3 WHEN 'archived' THEN 4 END;
    IF new_rank IS NULL OR old_rank IS NULL OR new_rank < old_rank THEN
      RAISE EXCEPTION 'ACADEMIC_TERM_ILLEGAL_TRANSITION';
    END IF;
  END IF;
  RETURN NEW;
END; $$;


--
-- Name: prevent_audit_mutation(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.prevent_audit_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  RAISE EXCEPTION 'PLATFORM_AUDIT_IMMUTABLE' USING ERRCODE='integrity_constraint_violation';
END; $$;


--
-- Name: prevent_financial_mutation(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.prevent_financial_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE mutable text[];
BEGIN
  IF TG_TABLE_NAME = 'fee_agreement_lines' THEN
    RAISE EXCEPTION 'FINANCIAL_ROW_IMMUTABLE';
  END IF;
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'FINANCIAL_ROW_IMMUTABLE';
  END IF;
  mutable := CASE TG_TABLE_NAME
    WHEN 'fee_receipts' THEN ARRAY['cancelled_at','cancelled_by','remarks']
    WHEN 'fee_adjustments' THEN ARRAY['approved_at','approved_by','reason']
    WHEN 'fee_refunds' THEN ARRAY['status','workflow_instance_id','paid_at','paid_by','updated_at']
    ELSE ARRAY[]::text[] END;
  IF (to_jsonb(NEW) - mutable) IS DISTINCT FROM (to_jsonb(OLD) - mutable) THEN
    RAISE EXCEPTION 'FINANCIAL_FIELD_IMMUTABLE';
  END IF;
  RETURN NEW;
END; $$;


--
-- Name: prevent_onboarding_mutation(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.prevent_onboarding_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'ONBOARDING_ROW_IMMUTABLE'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;


--
-- Name: refresh_student_summary(character varying); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.refresh_student_summary(p_student_id character varying DEFAULT NULL::character varying) RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF p_student_id IS NULL THEN
        -- Full refresh
        TRUNCATE attendance_summary;
        INSERT INTO attendance_summary
            (student_id, course_code, section_id, total_sessions, attended_sessions,
             attendance_percentage, academic_year, semester, institution_id)
        SELECT
            r.student_id, s.course_code, s.section_id,
            COUNT(*) AS total_sessions,
            COUNT(*) FILTER (WHERE r.status = 'present') AS attended_sessions,
            ROUND(100.0 * COUNT(*) FILTER (WHERE r.status = 'present') / NULLIF(COUNT(*), 0), 2),
            COALESCE(s.academic_year, '2026-27'),
            COALESCE(s.semester, 'I-Sem'),
            s.institution_id
        FROM attendance_records r
        JOIN attendance_sessions s ON s.id = r.session_id
        GROUP BY r.student_id, s.course_code, s.section_id,
                 s.academic_year, s.semester, s.institution_id;
    ELSE
        -- Single student refresh
        DELETE FROM attendance_summary WHERE student_id = p_student_id;
        INSERT INTO attendance_summary
            (student_id, course_code, section_id, total_sessions, attended_sessions,
             attendance_percentage, academic_year, semester, institution_id)
        SELECT
            r.student_id, s.course_code, s.section_id,
            COUNT(*), COUNT(*) FILTER (WHERE r.status = 'present'),
            ROUND(100.0 * COUNT(*) FILTER (WHERE r.status = 'present') / NULLIF(COUNT(*), 0), 2),
            COALESCE(s.academic_year, '2026-27'),
            COALESCE(s.semester, 'I-Sem'),
            s.institution_id
        FROM attendance_records r
        JOIN attendance_sessions s ON s.id = r.session_id
        WHERE r.student_id = p_student_id
        GROUP BY r.student_id, s.course_code, s.section_id,
                 s.academic_year, s.semester, s.institution_id;
    END IF;
END;
$$;


--
-- Name: trg_refresh_summary(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.trg_refresh_summary() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM refresh_student_summary(NEW.student_id);
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM refresh_student_summary(OLD.student_id);
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' THEN
        PERFORM refresh_student_summary(NEW.student_id);
        RETURN NEW;
    END IF;
END;
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: daily_attendance; Type: TABLE; Schema: analytics; Owner: -
--

CREATE TABLE analytics.daily_attendance (
    attendance_date date NOT NULL,
    institution_id character varying(20),
    course_code character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    total_enrolled integer NOT NULL,
    total_present integer NOT NULL,
    total_absent integer NOT NULL,
    total_late integer NOT NULL,
    total_suspicious integer NOT NULL,
    percentage double precision NOT NULL
);


--
-- Name: faculty_summary; Type: TABLE; Schema: analytics; Owner: -
--

CREATE TABLE analytics.faculty_summary (
    academic_year character varying(9) NOT NULL,
    semester character varying(20) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    course_code character varying(20) NOT NULL,
    total_sessions integer NOT NULL,
    avg_attendance double precision NOT NULL
);


--
-- Name: attendance_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attendance_records (
    id bigint NOT NULL,
    session_id character varying NOT NULL,
    student_id character varying(128) NOT NULL,
    status character varying(20) NOT NULL,
    confidence_score double precision,
    device_id character varying(100),
    ip_address character varying(45),
    user_agent character varying,
    scanned_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_attendance_status CHECK (((status)::text = ANY (ARRAY[('present'::character varying)::text, ('absent'::character varying)::text, ('late'::character varying)::text, ('suspicious'::character varying)::text, ('excused'::character varying)::text]))),
    CONSTRAINT ck_confidence_score_range CHECK (((confidence_score >= (0)::double precision) AND (confidence_score <= (1)::double precision)))
);

ALTER TABLE ONLY public.attendance_records FORCE ROW LEVEL SECURITY;


--
-- Name: attendance_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attendance_sessions (
    id character varying NOT NULL,
    institution_id character varying(20) NOT NULL,
    course_code character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    room_id character varying(50),
    slot_id integer,
    session_type character varying(20) NOT NULL,
    status character varying(20) NOT NULL,
    verification_policy json,
    otp_hash character varying(64),
    qr_secret character varying(128),
    qr_expires_at timestamp with time zone,
    started_at timestamp with time zone,
    ended_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    attendance_finalized boolean DEFAULT false NOT NULL,
    version integer DEFAULT 0 NOT NULL,
    submitted_at timestamp with time zone,
    academic_year character varying(7),
    semester character varying(20),
    board_id character varying(128),
    term_id character varying(64),
    CONSTRAINT ck_session_status CHECK (((status)::text = ANY (ARRAY[('IDLE'::character varying)::text, ('PREPARING'::character varying)::text, ('IGNITING'::character varying)::text, ('ACTIVE'::character varying)::text, ('CLOSED'::character varying)::text]))),
    CONSTRAINT ck_session_type CHECK (((session_type)::text = ANY (ARRAY[('regular'::character varying)::text, ('makeup'::character varying)::text, ('adhoc'::character varying)::text, ('exam'::character varying)::text])))
);

ALTER TABLE ONLY public.attendance_sessions FORCE ROW LEVEL SECURITY;


--
-- Name: courses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.courses (
    code character varying(20) NOT NULL,
    institution_id character varying(20) NOT NULL,
    name character varying(150) NOT NULL,
    department_id character varying(20),
    credits integer,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    short_name character varying(20),
    regulation_code character varying(20),
    CONSTRAINT ck_course_credits_positive CHECK ((credits > 0))
);

ALTER TABLE ONLY public.courses FORCE ROW LEVEL SECURITY;


--
-- Name: departments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.departments (
    id character varying(20) NOT NULL,
    institution_id character varying NOT NULL,
    name character varying(100) NOT NULL,
    code character varying(10),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.departments FORCE ROW LEVEL SECURITY;


--
-- Name: sections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sections (
    id character varying(50) NOT NULL,
    program_id character varying(20),
    name character varying(100) NOT NULL,
    academic_year character varying(7) NOT NULL,
    semester character varying(20) NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL,
    term_id character varying(64),
    batch_id integer,
    capacity integer
);

ALTER TABLE ONLY public.sections FORCE ROW LEVEL SECURITY;


--
-- Name: v_course_attendance; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.v_course_attendance AS
 SELECT s.course_code,
    c.name AS course_title,
    c.credits,
    c.department_id,
    d.name AS department_name,
    s.section_id,
    sect.name AS section_name,
    count(DISTINCT s.id) AS total_sessions,
    count(DISTINCT r.id) AS total_records,
    count(DISTINCT r.student_id) AS enrolled_students,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS overall_attendance_pct
   FROM ((((public.attendance_sessions s
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (c.department_id)::text)))
     LEFT JOIN public.sections sect ON (((sect.id)::text = (s.section_id)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  GROUP BY s.course_code, c.name, c.credits, c.department_id, d.name, s.section_id, sect.name
  ORDER BY s.course_code, s.section_id;


--
-- Name: VIEW v_course_attendance; Type: COMMENT; Schema: analytics; Owner: -
--

COMMENT ON VIEW analytics.v_course_attendance IS 'Per-course attendance aggregation across sections';


--
-- Name: v_daily_summary; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.v_daily_summary AS
 SELECT (s.created_at)::date AS session_date,
    s.course_code,
    c.name AS course_title,
    s.section_id,
    count(DISTINCT s.id) AS sessions_conducted,
    count(DISTINCT r.student_id) AS unique_students,
    count(r.id) AS total_records,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS daily_attendance_pct
   FROM ((public.attendance_sessions s
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  WHERE ((s.status)::text = 'completed'::text)
  GROUP BY ((s.created_at)::date), s.course_code, c.name, s.section_id
  ORDER BY ((s.created_at)::date) DESC;


--
-- Name: VIEW v_daily_summary; Type: COMMENT; Schema: analytics; Owner: -
--

COMMENT ON VIEW analytics.v_daily_summary IS 'Daily consolidated attendance statistics';


--
-- Name: faculty_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.faculty_profiles (
    id integer NOT NULL,
    user_id character varying(128) NOT NULL,
    employee_id character varying(50),
    department_id character varying(20),
    designation character varying(100),
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.faculty_profiles FORCE ROW LEVEL SECURITY;


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id character varying(128) NOT NULL,
    institution_id character varying(20),
    email character varying(255) NOT NULL,
    role character varying(20) NOT NULL,
    name character varying(150) NOT NULL,
    phone character varying(20),
    is_active boolean NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_test_account boolean DEFAULT false NOT NULL,
    firebase_uid character varying(255),
    auth_status character varying(20) DEFAULT 'pending'::character varying,
    first_login_completed boolean DEFAULT false,
    department_id character varying(20),
    permission_revoked_at timestamp with time zone,
    CONSTRAINT ck_users_role CHECK (((role)::text = ANY (ARRAY[('student'::character varying)::text, ('faculty'::character varying)::text, ('admin'::character varying)::text, ('super_admin'::character varying)::text, ('hod'::character varying)::text, ('principal'::character varying)::text, ('board'::character varying)::text, ('watchman'::character varying)::text, ('institution_admin'::character varying)::text]))),
    CONSTRAINT ck_users_tenant_or_pending CHECK (((institution_id IS NOT NULL) OR ((auth_status)::text = 'pending'::text)))
);

ALTER TABLE ONLY public.users FORCE ROW LEVEL SECURITY;


--
-- Name: v_faculty_attendance; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.v_faculty_attendance AS
 SELECT u.id AS faculty_id,
    u.name AS faculty_name,
    u.email,
    fp.employee_id,
    fp.department_id,
    d.name AS department_name,
    s.id AS session_id,
    s.course_code,
    c.name AS course_title,
    s.section_id,
    (s.created_at)::date AS session_date,
    s.started_at,
    s.ended_at,
    s.status AS session_status,
    count(r.id) AS total_students,
    count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)) AS present_count,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS attendance_pct
   FROM (((((public.users u
     JOIN public.faculty_profiles fp ON (((fp.user_id)::text = (u.id)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (fp.department_id)::text)))
     JOIN public.attendance_sessions s ON (((s.faculty_id)::text = (u.id)::text)))
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  WHERE ((u.deleted_at IS NULL) AND ((u.role)::text = 'faculty'::text))
  GROUP BY u.id, u.name, u.email, fp.employee_id, fp.department_id, d.name, s.id, s.course_code, c.name, s.section_id, s.created_at, s.started_at, s.ended_at, s.status
  ORDER BY s.created_at DESC;


--
-- Name: VIEW v_faculty_attendance; Type: COMMENT; Schema: analytics; Owner: -
--

COMMENT ON VIEW analytics.v_faculty_attendance IS 'Per-faculty session conduct summary';


--
-- Name: student_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_profiles (
    id integer NOT NULL,
    user_id character varying(128) NOT NULL,
    roll_number character varying(20) NOT NULL,
    section_id character varying(50),
    department_id character varying(20),
    program_id character varying(20),
    year integer,
    enrollment_year integer,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    dob date,
    gender character varying(10),
    personal_email character varying(255),
    father_name character varying(150),
    father_phone character varying(20),
    permanent_address text,
    admission_type character varying(30),
    entrance_rank integer,
    ssc_school character varying(250),
    ssc_score double precision,
    ssc_passout_year smallint,
    inter_college character varying(250),
    inter_score double precision,
    inter_passout_year smallint,
    diploma_college character varying(250),
    diploma_score double precision,
    diploma_passout_year smallint,
    btech_cgpa double precision,
    backlogs_count smallint,
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_student_profiles_year CHECK (((year >= 1) AND (year <= 12))),
    CONSTRAINT ck_student_year_range CHECK (((year >= 1) AND (year <= 5)))
);

ALTER TABLE ONLY public.student_profiles FORCE ROW LEVEL SECURITY;


--
-- Name: v_student_attendance; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.v_student_attendance AS
 SELECT u.id AS student_id,
    u.name AS student_name,
    u.email,
    sp.roll_number,
    sp.section_id,
    sp.department_id,
    d.name AS department_name,
    s.course_code,
    c.name AS course_title,
    count(r.id) AS total_sessions,
    count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)) AS attended_sessions,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS attendance_pct,
    count(r.id) FILTER (WHERE ((r.status)::text = 'late'::text)) AS late_sessions
   FROM (((((public.users u
     JOIN public.student_profiles sp ON (((sp.user_id)::text = (u.id)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (sp.department_id)::text)))
     JOIN public.attendance_records r ON (((r.student_id)::text = (u.id)::text)))
     JOIN public.attendance_sessions s ON (((s.id)::text = (r.session_id)::text)))
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
  WHERE ((u.deleted_at IS NULL) AND ((u.role)::text = 'student'::text))
  GROUP BY u.id, u.name, u.email, sp.roll_number, sp.section_id, sp.department_id, d.name, s.course_code, c.name
  ORDER BY u.name;


--
-- Name: VIEW v_student_attendance; Type: COMMENT; Schema: analytics; Owner: -
--

COMMENT ON VIEW analytics.v_student_attendance IS 'Per-student attendance summary across all courses';


--
-- Name: academic_terms; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.academic_terms (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(30) NOT NULL,
    name character varying(80) NOT NULL,
    academic_year character varying(7) NOT NULL,
    semester character varying(20) NOT NULL,
    term_no smallint,
    starts_on date,
    ends_on date,
    source character varying(20) DEFAULT 'convention'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    term_scheme character varying(20) DEFAULT 'semester'::character varying NOT NULL,
    status character varying(20) NOT NULL,
    CONSTRAINT ck_academic_terms_academic_year CHECK (((academic_year)::text ~ '^[0-9]{4}-[0-9]{2}$'::text)),
    CONSTRAINT ck_academic_terms_bounds CHECK (((starts_on IS NULL) OR (ends_on IS NULL) OR (starts_on < ends_on))),
    CONSTRAINT ck_academic_terms_ck_academic_terms_term_scheme CHECK (((term_scheme)::text = ANY (ARRAY[('annual'::character varying)::text, ('semester'::character varying)::text]))),
    CONSTRAINT ck_academic_terms_semester CHECK ((btrim((semester)::text) <> ''::text)),
    CONSTRAINT ck_academic_terms_source CHECK (((source)::text = ANY (ARRAY[('observed'::character varying)::text, ('convention'::character varying)::text, ('confirmed'::character varying)::text]))),
    CONSTRAINT ck_academic_terms_status CHECK (((status)::text = ANY (ARRAY[('draft'::character varying)::text, ('active'::character varying)::text, ('closing'::character varying)::text, ('archived'::character varying)::text])))
);

ALTER TABLE ONLY public.academic_terms FORCE ROW LEVEL SECURITY;


--
-- Name: admission_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.admission_batches (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(30) NOT NULL,
    name character varying(80) NOT NULL,
    admission_year integer NOT NULL,
    program_id character varying(20),
    regulation_id character varying(20),
    starts_on date,
    ends_on date,
    is_active boolean DEFAULT true NOT NULL,
    source character varying(20) DEFAULT 'configured'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_admission_batches_ck_admission_batches_bounds CHECK (((starts_on IS NULL) OR (ends_on IS NULL) OR (starts_on < ends_on))),
    CONSTRAINT ck_admission_batches_ck_admission_batches_code CHECK ((TRIM(BOTH FROM code) <> ''::text)),
    CONSTRAINT ck_admission_batches_ck_admission_batches_source CHECK (((source)::text = ANY (ARRAY[('configured'::character varying)::text, ('observed'::character varying)::text, ('imported'::character varying)::text]))),
    CONSTRAINT ck_admission_batches_ck_admission_batches_year CHECK (((admission_year >= 1900) AND (admission_year <= 2200)))
);

ALTER TABLE ONLY public.admission_batches FORCE ROW LEVEL SECURITY;


--
-- Name: admission_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.admission_batches_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: admission_batches_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.admission_batches_id_seq OWNED BY public.admission_batches.id;


--
-- Name: admission_contacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.admission_contacts (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    kind character varying(20) NOT NULL,
    name character varying(150),
    phone character varying(20),
    email character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.admission_contacts FORCE ROW LEVEL SECURITY;


--
-- Name: admissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.admissions (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    application_no character varying(40) NOT NULL,
    admission_no character varying(40),
    workflow_code character varying(80) DEFAULT 'admission.approval'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    state character varying(40) DEFAULT 'draft'::character varying NOT NULL,
    student_name character varying(150) NOT NULL,
    dob date,
    gender character varying(10),
    blood_group character varying(10),
    address text,
    city character varying(80),
    state_name character varying(80),
    pincode character varying(12),
    photo_url character varying(255),
    guardian_name character varying(150),
    guardian_relation character varying(30),
    guardian_phone character varying(20),
    guardian_email character varying(255),
    guardian_occupation character varying(80),
    previous_school character varying(200),
    previous_class character varying(60),
    previous_board character varying(80),
    previous_percentage double precision,
    previous_year integer,
    allergies text,
    chronic_conditions text,
    medication text,
    medical_notes text,
    source character varying(60),
    campaign character varying(80),
    counsellor character varying(128),
    enquiry_fee double precision,
    remarks text,
    approved_by character varying(128),
    approved_at timestamp with time zone,
    programme_id character varying(20),
    campus_id character varying(50),
    section_id character varying(50),
    roll_number character varying(30),
    batch_year integer,
    admission_type character varying(30),
    fee_structure_id character varying(40),
    fee_agreed_at timestamp with time zone,
    student_id character varying(128),
    enrolled_at timestamp with time zone,
    checklist_instance_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    academic_year character varying(7),
    batch_id integer,
    fee_selected_at timestamp with time zone,
    surname character varying(80),
    full_name character varying(200),
    house_name character varying(80),
    admission_date date,
    branch character varying(80),
    first_name character varying(80),
    middle_name character varying(80),
    last_name character varying(80),
    student_mobile character varying(20),
    student_email character varying(255),
    category character varying(20),
    study_session character varying(10),
    date_of_joining date,
    performance_contact character varying(20),
    emergency_contact character varying(20),
    contact_emails text
);

ALTER TABLE ONLY public.admissions FORCE ROW LEVEL SECURITY;


--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: alumni_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alumni_records (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    full_name character varying(150) NOT NULL,
    roll_number character varying(30),
    programme_id character varying(20),
    section_id character varying(50),
    academic_year character varying(7),
    batch_year integer,
    left_on date,
    leaving_reason text,
    destination character varying(150),
    email character varying(255),
    phone character varying(20),
    exit_request_id character varying(40),
    is_contactable boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.alumni_records FORCE ROW LEVEL SECURITY;


--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.api_keys (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    name character varying(120) NOT NULL,
    key_prefix character varying(16) NOT NULL,
    key_hash character varying(128) NOT NULL,
    scopes jsonb DEFAULT '[]'::jsonb NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    expires_at timestamp with time zone,
    last_used_at timestamp with time zone,
    request_count integer DEFAULT 0 NOT NULL,
    created_by character varying(128),
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.api_keys FORCE ROW LEVEL SECURITY;


--
-- Name: artifact_usage; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.artifact_usage (
    institution_id character varying(20) NOT NULL,
    user_id character varying(128) NOT NULL,
    kind character varying(48) NOT NULL,
    bytes bigint DEFAULT 0 NOT NULL,
    count integer DEFAULT 0 NOT NULL
);

ALTER TABLE ONLY public.artifact_usage FORCE ROW LEVEL SECURITY;


--
-- Name: artifacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.artifacts (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    owner_id character varying(128) NOT NULL,
    entity_type character varying(48) NOT NULL,
    entity_id character varying(36),
    kind character varying(48) NOT NULL,
    storage_path character varying(1024) NOT NULL,
    sha256 character varying(64) NOT NULL,
    mime character varying(128) NOT NULL,
    size_bytes bigint DEFAULT 0 NOT NULL,
    security_status character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.artifacts FORCE ROW LEVEL SECURITY;


--
-- Name: attendance_audit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attendance_audit (
    id bigint NOT NULL,
    attendance_record_id bigint NOT NULL,
    event_type character varying(30) NOT NULL,
    trust_score double precision,
    gps_latitude double precision,
    gps_longitude double precision,
    gps_accuracy double precision,
    device_fingerprint character varying(255),
    integrity_payload json,
    is_offline boolean NOT NULL,
    details character varying,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_audit_event_type CHECK (((event_type)::text = ANY (ARRAY[('marked'::character varying)::text, ('modified'::character varying)::text, ('disputed'::character varying)::text, ('rejected'::character varying)::text, ('reconciled'::character varying)::text]))),
    CONSTRAINT ck_trust_score_range CHECK (((trust_score >= (0)::double precision) AND (trust_score <= (1)::double precision)))
);

ALTER TABLE ONLY public.attendance_audit FORCE ROW LEVEL SECURITY;


--
-- Name: attendance_audit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.attendance_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendance_audit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.attendance_audit_id_seq OWNED BY public.attendance_audit.id;


--
-- Name: attendance_decisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attendance_decisions (
    id bigint NOT NULL,
    attendance_record_id bigint NOT NULL,
    trust_verdict character varying(20) NOT NULL,
    trust_score integer,
    decision_source character varying(30) NOT NULL,
    reason_code character varying(40),
    flags json,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    version smallint DEFAULT '1'::smallint NOT NULL,
    supersedes_decision_id bigint,
    actor_type character varying(20) NOT NULL,
    actor_id character varying(128),
    decision_effective_at timestamp with time zone,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.attendance_decisions FORCE ROW LEVEL SECURITY;


--
-- Name: COLUMN attendance_decisions.trust_verdict; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.trust_verdict IS 'ACCEPT | FLAG | REJECT | PENDING_AUDIT';


--
-- Name: COLUMN attendance_decisions.trust_score; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.trust_score IS '0-100';


--
-- Name: COLUMN attendance_decisions.decision_source; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.decision_source IS 'trust_engine | manual_faculty | system_fill | faculty_override';


--
-- Name: COLUMN attendance_decisions.reason_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.reason_code IS 'ROOTED_DEVICE | GPS_MISMATCH | QR_REPLAY | MANUAL_OVERRIDE | â€¦';


--
-- Name: COLUMN attendance_decisions.supersedes_decision_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.supersedes_decision_id IS 'previous decision version that this one replaces';


--
-- Name: COLUMN attendance_decisions.actor_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.actor_type IS 'TRUST_ENGINE | FACULTY | ADMIN | SYSTEM';


--
-- Name: COLUMN attendance_decisions.actor_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.actor_id IS 'user ID of the actor (nullable for system actions)';


--
-- Name: COLUMN attendance_decisions.decision_effective_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.attendance_decisions.decision_effective_at IS 'when the decision takes effect (may differ from created_at for retroactive corrections)';


--
-- Name: attendance_decisions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.attendance_decisions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendance_decisions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.attendance_decisions_id_seq OWNED BY public.attendance_decisions.id;


--
-- Name: attendance_records_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.attendance_records_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendance_records_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.attendance_records_id_seq OWNED BY public.attendance_records.id;


--
-- Name: attendance_summary; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attendance_summary (
    id integer NOT NULL,
    student_id character varying(128) NOT NULL,
    course_code character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    total_sessions integer NOT NULL,
    attended_sessions integer NOT NULL,
    attendance_percentage double precision NOT NULL,
    academic_year character varying(7) NOT NULL,
    semester character varying(20) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.attendance_summary FORCE ROW LEVEL SECURITY;


--
-- Name: attendance_summary_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.attendance_summary_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendance_summary_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.attendance_summary_id_seq OWNED BY public.attendance_summary.id;


--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_logs (
    id bigint NOT NULL,
    institution_id character varying(20) NOT NULL,
    user_id character varying(128),
    action character varying(50) NOT NULL,
    entity_type character varying(50) NOT NULL,
    entity_id character varying(100) NOT NULL,
    previous_value json,
    new_value json,
    ip_address character varying(45),
    user_agent character varying,
    reason character varying(500),
    "timestamp" timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.audit_logs FORCE ROW LEVEL SECURITY;


--
-- Name: audit_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.audit_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: audit_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.audit_logs_id_seq OWNED BY public.audit_logs.id;


--
-- Name: authority_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.authority_documents (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    document_type character varying(30) DEFAULT 'other'::character varying NOT NULL,
    title character varying(160) NOT NULL,
    source_channel character varying(20) DEFAULT 'manual'::character varying NOT NULL,
    source_ref character varying(255),
    file_hash character varying(64),
    file_path character varying(255),
    declared_on date NOT NULL,
    published_on date,
    effective_from date,
    effective_to date,
    status character varying(20) DEFAULT 'received'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    supersedes_id integer,
    payload json DEFAULT '{}'::json NOT NULL,
    notes text,
    declared_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_authority_documents_ck_authority_documents_bounds CHECK (((effective_to IS NULL) OR (effective_from IS NULL) OR (effective_to >= effective_from))),
    CONSTRAINT ck_authority_documents_ck_authority_documents_channel CHECK (((source_channel)::text = ANY (ARRAY[('whatsapp'::character varying)::text, ('email'::character varying)::text, ('portal'::character varying)::text, ('manual'::character varying)::text, ('pdf'::character varying)::text]))),
    CONSTRAINT ck_authority_documents_ck_authority_documents_status CHECK (((status)::text = ANY (ARRAY[('received'::character varying)::text, ('validated'::character varying)::text, ('published'::character varying)::text, ('superseded'::character varying)::text, ('rejected'::character varying)::text]))),
    CONSTRAINT ck_authority_documents_ck_authority_documents_type CHECK (((document_type)::text = ANY (ARRAY[('holiday'::character varying)::text, ('exam_series'::character varying)::text, ('timetable'::character varying)::text, ('substitute'::character varying)::text, ('event'::character varying)::text, ('fee_schedule'::character varying)::text, ('result'::character varying)::text, ('other'::character varying)::text])))
);

ALTER TABLE ONLY public.authority_documents FORCE ROW LEVEL SECURITY;


--
-- Name: authority_documents_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.authority_documents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: authority_documents_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.authority_documents_id_seq OWNED BY public.authority_documents.id;


--
-- Name: board_commands; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_commands (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    board_profile_id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    command character varying(32) NOT NULL,
    delay_seconds integer DEFAULT 60 NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    issued_by character varying(128) DEFAULT ''::character varying NOT NULL,
    delivered_at timestamp with time zone,
    ack_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_board_commands_command CHECK (((command)::text = ANY (ARRAY[('restart'::character varying)::text, ('shutdown'::character varying)::text, ('cancel_shutdown'::character varying)::text]))),
    CONSTRAINT ck_board_commands_status CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('delivered'::character varying)::text, ('acknowledged'::character varying)::text, ('failed'::character varying)::text])))
);

ALTER TABLE ONLY public.board_commands FORCE ROW LEVEL SECURITY;


--
-- Name: board_configs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_configs (
    id integer NOT NULL,
    board_id character varying(128),
    institution_id character varying(20),
    config_version integer DEFAULT 1 NOT NULL,
    flags json,
    ui_overrides json,
    force_update json,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.board_configs FORCE ROW LEVEL SECURITY;


--
-- Name: board_configs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.board_configs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: board_configs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.board_configs_id_seq OWNED BY public.board_configs.id;


--
-- Name: board_drift_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_drift_logs (
    id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    room_id character varying(50),
    server_received_at_ms bigint NOT NULL,
    board_timestamp_ms bigint NOT NULL,
    drift_ms integer NOT NULL,
    uptime_seconds integer,
    app_version character varying(20),
    screen_state character varying(30),
    drift_detected boolean DEFAULT false NOT NULL,
    recorded_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.board_drift_logs FORCE ROW LEVEL SECURITY;


--
-- Name: board_drift_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.board_drift_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: board_drift_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.board_drift_logs_id_seq OWNED BY public.board_drift_logs.id;


--
-- Name: board_heartbeats; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_heartbeats (
    id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    screen_state character varying(30),
    uptime_seconds integer,
    app_version character varying(20),
    last_heartbeat_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.board_heartbeats FORCE ROW LEVEL SECURITY;


--
-- Name: board_heartbeats_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.board_heartbeats_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: board_heartbeats_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.board_heartbeats_id_seq OWNED BY public.board_heartbeats.id;


--
-- Name: board_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_profiles (
    id bigint NOT NULL,
    user_id character varying(128) NOT NULL,
    room_id character varying(50),
    device_name character varying(150),
    hardware_fingerprint character varying(255),
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    deleted_at timestamp without time zone,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    last_heartbeat_at timestamp with time zone,
    last_telemetry_at timestamp with time zone,
    app_version character varying(20),
    screen_state character varying(30),
    os_name character varying(50),
    os_version character varying(100),
    firmware_version character varying(50),
    brand character varying(50),
    model character varying(100),
    motherboard_serial character varying(100),
    disk_serial character varying(100),
    cpu_id character varying(100),
    cpu_model character varying(200),
    cpu_cores smallint,
    cpu_arch character varying(20),
    ram_gb smallint,
    ram_total_gb double precision,
    storage_type character varying(20),
    storage_total_gb double precision,
    mac_address character varying(20),
    network_wifi_mac character varying(20),
    network_ip character varying(45),
    screen_resolution character varying(20),
    screen_size_inch double precision,
    touch_capable boolean,
    cpu_load_percent double precision,
    memory_usage_mb integer,
    storage_free_gb double precision,
    ram_free_gb double precision,
    network_latency_ms integer,
    hardware_details jsonb,
    section_id character varying(50),
    year integer,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.board_profiles FORCE ROW LEVEL SECURITY;


--
-- Name: board_profiles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.board_profiles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: board_profiles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.board_profiles_id_seq OWNED BY public.board_profiles.id;


--
-- Name: board_update_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.board_update_logs (
    id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    current_version character varying(20) NOT NULL,
    previous_version character varying(20),
    status character varying(20) DEFAULT 'completed'::character varying NOT NULL,
    stable_startups integer DEFAULT 0 NOT NULL,
    rollback_count integer DEFAULT 0 NOT NULL,
    recorded_at timestamp with time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.board_update_logs FORCE ROW LEVEL SECURITY;


--
-- Name: board_update_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.board_update_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: board_update_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.board_update_logs_id_seq OWNED BY public.board_update_logs.id;


--
-- Name: bus_boardings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bus_boardings (
    id bigint NOT NULL,
    trip_id bigint NOT NULL,
    card_uid character varying(32) NOT NULL,
    direction character varying(8) DEFAULT 'IN'::character varying NOT NULL,
    detected_at_utc timestamp with time zone,
    device_generated_at_ms bigint,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.bus_boardings FORCE ROW LEVEL SECURITY;


--
-- Name: bus_boardings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bus_boardings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bus_boardings_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bus_boardings_id_seq OWNED BY public.bus_boardings.id;


--
-- Name: bus_devices; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bus_devices (
    id bigint NOT NULL,
    device_uid character varying(48) NOT NULL,
    pairing_secret_hash character varying(255) NOT NULL,
    label character varying(80),
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    active_trip_id bigint,
    last_seen_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.bus_devices FORCE ROW LEVEL SECURITY;


--
-- Name: bus_devices_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bus_devices_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bus_devices_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bus_devices_id_seq OWNED BY public.bus_devices.id;


--
-- Name: bus_positions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bus_positions (
    id bigint NOT NULL,
    device_id bigint NOT NULL,
    trip_id bigint,
    source character varying(12) DEFAULT 'phone'::character varying NOT NULL,
    lat double precision NOT NULL,
    lng double precision NOT NULL,
    speed_kph double precision,
    hdop double precision,
    sats integer,
    recorded_at_utc timestamp with time zone,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.bus_positions FORCE ROW LEVEL SECURITY;


--
-- Name: bus_positions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bus_positions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bus_positions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bus_positions_id_seq OWNED BY public.bus_positions.id;


--
-- Name: bus_tap_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bus_tap_events (
    id bigint NOT NULL,
    trip_id bigint NOT NULL,
    device_id bigint NOT NULL,
    card_uid character varying(32) NOT NULL,
    direction character varying(8) NOT NULL,
    lat double precision,
    lng double precision,
    detected_at_utc timestamp with time zone,
    received_at timestamp with time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.bus_tap_events FORCE ROW LEVEL SECURITY;


--
-- Name: bus_tap_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bus_tap_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bus_tap_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bus_tap_events_id_seq OWNED BY public.bus_tap_events.id;


--
-- Name: bus_trips; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bus_trips (
    id bigint NOT NULL,
    device_id bigint NOT NULL,
    status character varying(16) DEFAULT 'ACTIVE'::character varying NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.bus_trips FORCE ROW LEVEL SECURITY;


--
-- Name: bus_trips_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bus_trips_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bus_trips_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bus_trips_id_seq OWNED BY public.bus_trips.id;


--
-- Name: calendar_actions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calendar_actions (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    name character varying(120) NOT NULL,
    action_type character varying(40) NOT NULL,
    module_code character varying(30) NOT NULL,
    trigger_type character varying(20) DEFAULT 'time'::character varying NOT NULL,
    trigger_date date,
    trigger_time time without time zone,
    source_code character varying(30),
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(50),
    conditions json DEFAULT '{}'::json NOT NULL,
    payload json DEFAULT '{}'::json NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    status character varying(20) DEFAULT 'published'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    authority_roles json DEFAULT '[]'::json NOT NULL,
    last_dispatched_on date,
    dispatch_count integer DEFAULT 0 NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_calendar_actions_ck_calendar_actions_source_field CHECK ((((trigger_type)::text <> 'calendar_event'::text) OR (source_code IS NOT NULL))),
    CONSTRAINT ck_calendar_actions_ck_calendar_actions_status CHECK (((status)::text = ANY (ARRAY[('draft'::character varying)::text, ('published'::character varying)::text, ('paused'::character varying)::text, ('cancelled'::character varying)::text]))),
    CONSTRAINT ck_calendar_actions_ck_calendar_actions_time_fields CHECK ((((trigger_type)::text <> 'time'::text) OR ((trigger_date IS NOT NULL) AND (trigger_time IS NOT NULL)))),
    CONSTRAINT ck_calendar_actions_ck_calendar_actions_trigger CHECK (((trigger_type)::text = ANY (ARRAY[('time'::character varying)::text, ('calendar_event'::character varying)::text, ('threshold'::character varying)::text])))
);

ALTER TABLE ONLY public.calendar_actions FORCE ROW LEVEL SECURITY;


--
-- Name: calendar_actions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.calendar_actions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: calendar_actions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.calendar_actions_id_seq OWNED BY public.calendar_actions.id;


--
-- Name: calendar_day_tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calendar_day_tasks (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    target_date date NOT NULL,
    title character varying(120) NOT NULL,
    notes text,
    task_type character varying(20) DEFAULT 'task'::character varying NOT NULL,
    status character varying(20) DEFAULT 'planned'::character varying NOT NULL,
    start_time time without time zone,
    end_time time without time zone,
    assignee_id character varying(128),
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_calendar_day_tasks_ck_calendar_day_tasks_status CHECK (((status)::text = ANY (ARRAY[('planned'::character varying)::text, ('in_progress'::character varying)::text, ('done'::character varying)::text, ('cancelled'::character varying)::text]))),
    CONSTRAINT ck_calendar_day_tasks_ck_calendar_day_tasks_time_order_nulls CHECK (((end_time IS NULL) OR (start_time IS NOT NULL))),
    CONSTRAINT ck_calendar_day_tasks_ck_calendar_day_tasks_type CHECK (((task_type)::text = ANY (ARRAY[('task'::character varying)::text, ('event'::character varying)::text, ('reminder'::character varying)::text, ('follow_up'::character varying)::text])))
);

ALTER TABLE ONLY public.calendar_day_tasks FORCE ROW LEVEL SECURITY;


--
-- Name: calendar_day_tasks_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.calendar_day_tasks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: calendar_day_tasks_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.calendar_day_tasks_id_seq OWNED BY public.calendar_day_tasks.id;


--
-- Name: calendar_days; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calendar_days (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    date date NOT NULL,
    name character varying(100) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    kind character varying(20) DEFAULT 'holiday'::character varying NOT NULL,
    follows_day smallint,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(50),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    reason_code character varying(30),
    notes text,
    ends_on date,
    is_half_day boolean DEFAULT false NOT NULL,
    half_day_part character varying(10),
    half_day_boundary_time time without time zone,
    source character varying(20) DEFAULT 'authority'::character varying NOT NULL,
    declared_by character varying(128),
    declared_at timestamp with time zone,
    CONSTRAINT ck_calendar_days_follows_day CHECK (((follows_day IS NULL) OR ((follows_day >= 1) AND (follows_day <= 7)))),
    CONSTRAINT ck_calendar_days_kind CHECK (((kind)::text = ANY (ARRAY[('holiday'::character varying)::text, ('working'::character varying)::text, ('exam'::character varying)::text, ('event'::character varying)::text]))),
    CONSTRAINT ck_calendar_days_scope_type CHECK (((scope_type)::text = ANY (ARRAY[('institution'::character varying)::text, ('campus'::character varying)::text, ('department'::character varying)::text, ('program'::character varying)::text, ('section'::character varying)::text])))
);

ALTER TABLE ONLY public.calendar_days FORCE ROW LEVEL SECURITY;


--
-- Name: calendar_days_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.calendar_days_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: calendar_days_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.calendar_days_id_seq OWNED BY public.calendar_days.id;


--
-- Name: calendar_declarations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calendar_declarations (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    category_code character varying(30) NOT NULL,
    name character varying(100) NOT NULL,
    starts_on date NOT NULL,
    ends_on date,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(50),
    is_half_day boolean DEFAULT false NOT NULL,
    half_day_part character varying(10),
    half_day_boundary_time time without time zone,
    follows_day smallint,
    reason_code character varying(30),
    notes text,
    status character varying(20) DEFAULT 'published'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    source_module character varying(30) DEFAULT 'attendance_core'::character varying NOT NULL,
    authority_id character varying(128),
    declared_at timestamp with time zone,
    payload json DEFAULT '{}'::json NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    timetable_version_id character varying(64),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_bounds CHECK (((ends_on IS NULL) OR (ends_on >= starts_on))),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_category CHECK (((category_code)::text = ANY (ARRAY[('holiday'::character varying)::text, ('working'::character varying)::text, ('exam'::character varying)::text, ('academic_plan'::character varying)::text, ('event'::character varying)::text]))),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_follows_day CHECK (((follows_day IS NULL) OR ((follows_day >= 1) AND (follows_day <= 7)))),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_half_day CHECK (((NOT is_half_day) OR ((half_day_part IS NOT NULL) AND (half_day_boundary_time IS NOT NULL)))),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_scope_type CHECK (((scope_type)::text = ANY (ARRAY[('institution'::character varying)::text, ('campus'::character varying)::text, ('department'::character varying)::text, ('program'::character varying)::text, ('section'::character varying)::text]))),
    CONSTRAINT ck_calendar_declarations_ck_calendar_declarations_status CHECK (((status)::text = ANY (ARRAY[('draft'::character varying)::text, ('published'::character varying)::text, ('superseded'::character varying)::text])))
);

ALTER TABLE ONLY public.calendar_declarations FORCE ROW LEVEL SECURITY;


--
-- Name: calendar_declarations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.calendar_declarations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: calendar_declarations_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.calendar_declarations_id_seq OWNED BY public.calendar_declarations.id;


--
-- Name: calendar_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calendar_sources (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(30) NOT NULL,
    label character varying(80) NOT NULL,
    color character varying(20) NOT NULL,
    module character varying(30) NOT NULL,
    authority_roles json NOT NULL,
    visible_by_default boolean DEFAULT true NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_calendar_sources_ck_calendar_sources_color CHECK (((color)::text ~~ '#%'::text))
);

ALTER TABLE ONLY public.calendar_sources FORCE ROW LEVEL SECURITY;


--
-- Name: campuses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.campuses (
    id character varying(50) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(150) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_campuses_ck_campuses_code CHECK ((TRIM(BOTH FROM code) <> ''::text)),
    CONSTRAINT ck_campuses_ck_campuses_name CHECK ((TRIM(BOTH FROM name) <> ''::text))
);

ALTER TABLE ONLY public.campuses FORCE ROW LEVEL SECURITY;


--
-- Name: checklist_instances; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checklist_instances (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    template_code character varying(60) NOT NULL,
    family character varying(20) DEFAULT 'issue'::character varying NOT NULL,
    subject_type character varying(60) NOT NULL,
    subject_id character varying(80) NOT NULL,
    status character varying(20) DEFAULT 'open'::character varying NOT NULL,
    closed_by character varying(128),
    closed_at timestamp with time zone,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.checklist_instances FORCE ROW LEVEL SECURITY;


--
-- Name: checklist_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checklist_items (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    instance_id character varying(40) NOT NULL,
    item_key character varying(60) NOT NULL,
    label character varying(160) NOT NULL,
    is_required boolean DEFAULT true NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    remark text,
    completed_by character varying(128),
    completed_at timestamp with time zone,
    "order" integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.checklist_items FORCE ROW LEVEL SECURITY;


--
-- Name: checklist_templates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checklist_templates (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(60) NOT NULL,
    family character varying(20) DEFAULT 'issue'::character varying NOT NULL,
    name character varying(120) NOT NULL,
    module_code character varying(40) DEFAULT 'attendance_core'::character varying NOT NULL,
    items jsonb DEFAULT '[]'::jsonb NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.checklist_templates FORCE ROW LEVEL SECURITY;


--
-- Name: configs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.configs (
    config_key character varying(100) NOT NULL,
    config_value json NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: course_outcomes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.course_outcomes (
    id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    regulation_id character varying(20) NOT NULL,
    co_number integer NOT NULL,
    description text NOT NULL,
    bloom_level character varying(20),
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.course_outcomes FORCE ROW LEVEL SECURITY;


--
-- Name: database_health_snapshots; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.database_health_snapshots (
    id bigint NOT NULL,
    snapshot_date date NOT NULL,
    table_name character varying NOT NULL,
    schema_name character varying DEFAULT 'public'::character varying NOT NULL,
    row_count bigint NOT NULL,
    table_size_bytes bigint,
    index_size_bytes bigint,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: database_health_snapshots_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.database_health_snapshots_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: database_health_snapshots_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.database_health_snapshots_id_seq OWNED BY public.database_health_snapshots.id;


--
-- Name: device_tokens; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.device_tokens (
    id character varying(36) NOT NULL,
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    token text NOT NULL,
    platform character varying(20),
    last_seen timestamp without time zone DEFAULT now() NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.device_tokens FORCE ROW LEVEL SECURITY;


--
-- Name: devices; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.devices (
    id integer NOT NULL,
    user_id character varying(128) NOT NULL,
    device_fingerprint character varying(255) NOT NULL,
    device_info json,
    platform character varying(20),
    fcm_token character varying(512),
    is_trusted boolean NOT NULL,
    is_rooted boolean NOT NULL,
    last_seen_at timestamp with time zone,
    status character varying(20) NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_device_status CHECK (((status)::text = ANY (ARRAY[('active'::character varying)::text, ('pending_approval'::character varying)::text, ('suspended'::character varying)::text])))
);

ALTER TABLE ONLY public.devices FORCE ROW LEVEL SECURITY;


--
-- Name: devices_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.devices_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: devices_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.devices_id_seq OWNED BY public.devices.id;


--
-- Name: discipline_categories; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.discipline_categories (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.discipline_categories FORCE ROW LEVEL SECURITY;


--
-- Name: discipline_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.discipline_records (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    type_id character varying(40) NOT NULL,
    occurred_on character varying(20),
    details text,
    action_taken character varying(255),
    status character varying(20) DEFAULT 'open'::character varying NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by character varying(128),
    recorded_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.discipline_records FORCE ROW LEVEL SECURITY;


--
-- Name: discipline_types; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.discipline_types (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    category_id character varying(40) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(150) NOT NULL,
    severity character varying(20) DEFAULT 'minor'::character varying NOT NULL,
    blocks_exit boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.discipline_types FORCE ROW LEVEL SECURITY;


--
-- Name: dnd_registry; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.dnd_registry (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    phone character varying(20) NOT NULL,
    reason character varying(120),
    source character varying(60),
    is_active boolean DEFAULT true NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.dnd_registry FORCE ROW LEVEL SECURITY;


--
-- Name: document_series; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_series (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    series_key character varying(60) NOT NULL,
    scope_chain character varying(120) DEFAULT 'default'::character varying NOT NULL,
    prefix character varying(20) DEFAULT ''::character varying NOT NULL,
    suffix character varying(20) DEFAULT ''::character varying NOT NULL,
    padding integer DEFAULT 6 NOT NULL,
    fiscal_key character varying(20) DEFAULT ''::character varying NOT NULL,
    next_value integer DEFAULT 1 NOT NULL,
    last_issued_value integer,
    last_issued_at timestamp with time zone,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.document_series FORCE ROW LEVEL SECURITY;


--
-- Name: domain_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.domain_events (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    event_type character varying(80) NOT NULL,
    aggregate_type character varying(60) NOT NULL,
    aggregate_id character varying(80) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    dedupe_key character varying(160),
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    published_at timestamp with time zone
);

ALTER TABLE ONLY public.domain_events FORCE ROW LEVEL SECURITY;


--
-- Name: email_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.email_messages (
    recipient character varying(320) NOT NULL,
    subject character varying(300) NOT NULL,
    id character varying(40) NOT NULL,
    institution_id character varying(20),
    body text NOT NULL,
    event character varying(60),
    campaign_id character varying(60),
    recipient_user_id character varying(128),
    status character varying(20) DEFAULT 'queued'::character varying NOT NULL,
    provider character varying(40),
    provider_message_id character varying(120),
    error text,
    queued_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    delivered_at timestamp with time zone,
    failed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.email_messages FORCE ROW LEVEL SECURITY;


--
-- Name: enrollment_import_queue; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.enrollment_import_queue (
    id uuid NOT NULL,
    student_id character varying NOT NULL,
    section_id character varying,
    course_code character varying,
    academic_year character varying,
    semester character varying,
    status character varying DEFAULT 'pending'::character varying NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT now(),
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.enrollment_import_queue FORCE ROW LEVEL SECURITY;


--
-- Name: enrollments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.enrollments (
    id integer NOT NULL,
    student_id character varying(128) NOT NULL,
    course_code character varying(20),
    section_id character varying(50) NOT NULL,
    academic_year character varying(7) NOT NULL,
    semester character varying(20) NOT NULL,
    status character varying(20) NOT NULL,
    enrolled_at timestamp with time zone DEFAULT now() NOT NULL,
    dropped_at timestamp with time zone,
    institution_id character varying(20) NOT NULL,
    term_id character varying(64),
    CONSTRAINT ck_enrollment_status CHECK (((status)::text = ANY (ARRAY[('active'::character varying)::text, ('completed'::character varying)::text, ('dropped'::character varying)::text, ('failed'::character varying)::text])))
);

ALTER TABLE ONLY public.enrollments FORCE ROW LEVEL SECURITY;


--
-- Name: enrollments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.enrollments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: enrollments_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.enrollments_id_seq OWNED BY public.enrollments.id;


--
-- Name: exam_cycles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_cycles (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exam_type_id character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    section_id character varying(50),
    programme_id character varying(20),
    academic_year character varying(7),
    term_id character varying(40),
    exam_date date,
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'exam.publication'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    passing_percentage double precision,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exam_cycles FORCE ROW LEVEL SECURITY;


--
-- Name: exam_marks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_marks (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exam_cycle_id character varying(40) NOT NULL,
    registration_id character varying(40) NOT NULL,
    exam_subject_id character varying(40) NOT NULL,
    marks_obtained double precision,
    grade character varying(40),
    remarks character varying(255),
    entered_by character varying(128),
    entered_at timestamp with time zone
);

ALTER TABLE ONLY public.exam_marks FORCE ROW LEVEL SECURITY;


--
-- Name: exam_registrations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_registrations (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exam_cycle_id character varying(40) NOT NULL,
    student_id character varying(128) NOT NULL,
    roll_number character varying(30),
    is_absent boolean DEFAULT false NOT NULL,
    absent_reason character varying(120),
    registered_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exam_registrations FORCE ROW LEVEL SECURITY;


--
-- Name: exam_seating; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_seating (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exam_cycle_id character varying(40) NOT NULL,
    registration_id character varying(40) NOT NULL,
    room_id character varying(50) NOT NULL,
    seat_number character varying(20) NOT NULL,
    row_label character varying(20),
    seat_label character varying(20),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exam_seating FORCE ROW LEVEL SECURITY;


--
-- Name: exam_series; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_series (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    term_id character varying(64) NOT NULL,
    regulation_id character varying(20),
    program_id character varying(20),
    code character varying(50) NOT NULL,
    name character varying(120) NOT NULL,
    exam_kind character varying(20) DEFAULT 'regular'::character varying NOT NULL,
    eligible_batches json DEFAULT '[]'::json NOT NULL,
    session_windows json DEFAULT '["FN", "AN"]'::json NOT NULL,
    starts_on date NOT NULL,
    ends_on date NOT NULL,
    fee_start_on date,
    fee_end_on date,
    fee_late_slabs json DEFAULT '[]'::json NOT NULL,
    hall_ticket_rule json DEFAULT '{}'::json NOT NULL,
    result_release_at timestamp with time zone,
    result_release_note character varying(200),
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    source_notice_ref character varying(200),
    effective_from date,
    effective_to date,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    source_document_id integer,
    CONSTRAINT ck_exam_series_ck_exam_series_bounds CHECK ((ends_on >= starts_on)),
    CONSTRAINT ck_exam_series_ck_exam_series_fee_bounds CHECK (((fee_end_on IS NULL) OR (fee_start_on IS NULL) OR (fee_end_on >= fee_start_on))),
    CONSTRAINT ck_exam_series_ck_exam_series_kind CHECK (((exam_kind)::text = ANY (ARRAY[('mid'::character varying)::text, ('regular'::character varying)::text, ('supplementary'::character varying)::text, ('honors'::character varying)::text]))),
    CONSTRAINT ck_exam_series_ck_exam_series_status CHECK (((status)::text = ANY (ARRAY[('draft'::character varying)::text, ('published'::character varying)::text, ('superseded'::character varying)::text, ('cancelled'::character varying)::text])))
);

ALTER TABLE ONLY public.exam_series FORCE ROW LEVEL SECURITY;


--
-- Name: exam_series_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.exam_series_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: exam_series_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.exam_series_id_seq OWNED BY public.exam_series.id;


--
-- Name: exam_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_sessions (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    declaration_id integer,
    exam_name character varying(120) NOT NULL,
    series character varying(40),
    session_label character varying(40),
    syllabus character varying(120),
    course_code character varying(50),
    section_id character varying(50),
    exam_date date NOT NULL,
    start_time time without time zone NOT NULL,
    end_time time without time zone NOT NULL,
    seating_start_time time without time zone,
    seating_end_time time without time zone,
    room_id character varying(50),
    status character varying(20) DEFAULT 'scheduled'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    exam_series_id integer,
    session_window character varying(10),
    CONSTRAINT ck_exam_sessions_ck_exam_sessions_status CHECK (((status)::text = ANY (ARRAY[('scheduled'::character varying)::text, ('published'::character varying)::text, ('cancelled'::character varying)::text]))),
    CONSTRAINT ck_exam_sessions_ck_exam_sessions_time_order CHECK ((end_time > start_time)),
    CONSTRAINT ck_exam_sessions_ck_exam_sessions_window CHECK (((session_window IS NULL) OR ((session_window)::text = ANY (ARRAY[('FN'::character varying)::text, ('AN'::character varying)::text, ('EVENING'::character varying)::text]))))
);

ALTER TABLE ONLY public.exam_sessions FORCE ROW LEVEL SECURITY;


--
-- Name: exam_sessions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.exam_sessions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: exam_sessions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.exam_sessions_id_seq OWNED BY public.exam_sessions.id;


--
-- Name: exam_subjects; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_subjects (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exam_cycle_id character varying(40) NOT NULL,
    subject_code character varying(40) NOT NULL,
    name character varying(150) NOT NULL,
    max_marks double precision DEFAULT '100'::double precision NOT NULL,
    weight double precision DEFAULT '1'::double precision NOT NULL,
    exam_date date,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exam_subjects FORCE ROW LEVEL SECURITY;


--
-- Name: exam_types; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exam_types (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    weight double precision DEFAULT '1'::double precision NOT NULL,
    is_public boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exam_types FORCE ROW LEVEL SECURITY;


--
-- Name: exit_clearances; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exit_clearances (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exit_request_id character varying(40) NOT NULL,
    kind character varying(40) NOT NULL,
    is_cleared boolean DEFAULT false NOT NULL,
    is_blocking boolean DEFAULT true NOT NULL,
    detail text,
    cleared_by character varying(128),
    cleared_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exit_clearances FORCE ROW LEVEL SECURITY;


--
-- Name: exit_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exit_documents (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    exit_request_id character varying(40) NOT NULL,
    student_id character varying(128) NOT NULL,
    kind character varying(40) NOT NULL,
    number character varying(40),
    issued_by character varying(128),
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone,
    revoked_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exit_documents FORCE ROW LEVEL SECURITY;


--
-- Name: exit_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.exit_requests (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    reason text,
    destination character varying(150),
    last_day character varying(20),
    status character varying(20) DEFAULT 'requested'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'exit.tc'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    requested_by character varying(128),
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.exit_requests FORCE ROW LEVEL SECURITY;


--
-- Name: faculty_allocations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.faculty_allocations (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    course_code character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    academic_year character varying(7) NOT NULL,
    semester integer NOT NULL,
    regulation_id character varying(36) NOT NULL,
    is_primary boolean DEFAULT true NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    updated_at timestamp without time zone DEFAULT now() NOT NULL,
    term_id character varying(64)
);

ALTER TABLE ONLY public.faculty_allocations FORCE ROW LEVEL SECURITY;


--
-- Name: faculty_period_alerts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.faculty_period_alerts (
    id character varying(36) NOT NULL,
    timetable_slot_id integer NOT NULL,
    faculty_id character varying(128) NOT NULL,
    institution_id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    section_id character varying(36) NOT NULL,
    room_id character varying(36),
    alert_type character varying(20) NOT NULL,
    trigger_minutes integer NOT NULL,
    sent_at timestamp with time zone NOT NULL,
    delivery_status character varying(20) DEFAULT 'sent'::character varying NOT NULL,
    error_message text,
    session_exists boolean,
    context_data json,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_faculty_period_alerts_ck_faculty_period_alerts_alert_type CHECK (((alert_type)::text = ANY (ARRAY[('pre_class_reminder'::character varying)::text, ('late_start_alert'::character varying)::text, ('overdue_start_alert'::character varying)::text, ('assigned_alert'::character varying)::text, ('reassigned_alert'::character varying)::text, ('admin_escalation'::character varying)::text]))),
    CONSTRAINT ck_faculty_period_alerts_ck_period_alerts_status CHECK (((delivery_status)::text = ANY (ARRAY[('sent'::character varying)::text, ('failed'::character varying)::text])))
);

ALTER TABLE ONLY public.faculty_period_alerts FORCE ROW LEVEL SECURITY;


--
-- Name: faculty_pins; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.faculty_pins (
    faculty_id character varying(128) NOT NULL,
    pin_hash character varying(128) NOT NULL,
    pin_salt character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    pin_lookup_hash character varying(64),
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.faculty_pins FORCE ROW LEVEL SECURITY;


--
-- Name: faculty_profiles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.faculty_profiles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: faculty_profiles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.faculty_profiles_id_seq OWNED BY public.faculty_profiles.id;


--
-- Name: feature_flags; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.feature_flags (
    key character varying(100) NOT NULL,
    enabled boolean NOT NULL,
    description character varying(255),
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: fee_adjustments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_adjustments (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    agreement_id character varying(40),
    head_id character varying(40),
    kind character varying(20) DEFAULT 'credit'::character varying NOT NULL,
    amount numeric(14,2) DEFAULT '0'::double precision NOT NULL,
    reason text,
    approved_by character varying(128),
    approved_at timestamp with time zone,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    academic_year character varying(7),
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_adjustments FORCE ROW LEVEL SECURITY;


--
-- Name: fee_agreement_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_agreement_lines (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    agreement_id character varying(40) NOT NULL,
    head_id character varying(40) NOT NULL,
    agreed_amount numeric(14,2) DEFAULT '0'::double precision NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_agreement_lines FORCE ROW LEVEL SECURITY;


--
-- Name: fee_agreements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_agreements (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    structure_id character varying(40),
    admission_id character varying(40),
    academic_year character varying(7),
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    agreed_total numeric(14,2) DEFAULT '0'::double precision NOT NULL,
    agreed_at timestamp with time zone DEFAULT now() NOT NULL,
    agreed_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_agreements FORCE ROW LEVEL SECURITY;


--
-- Name: fee_firms; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_firms (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    description text,
    is_active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.fee_firms FORCE ROW LEVEL SECURITY;


--
-- Name: fee_heads; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_heads (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    firm_id character varying(40) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    recurrence character varying(20) DEFAULT 'once'::character varying NOT NULL,
    is_mandatory boolean DEFAULT true NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.fee_heads FORCE ROW LEVEL SECURITY;


--
-- Name: fee_instalments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_instalments (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    agreement_id character varying(40) NOT NULL,
    head_id character varying(40),
    sequence integer NOT NULL,
    due_date date,
    amount numeric(14,2) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_instalments FORCE ROW LEVEL SECURITY;


--
-- Name: fee_receipts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_receipts (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    agreement_id character varying(40),
    head_id character varying(40),
    number character varying(40) NOT NULL,
    amount numeric(14,2) NOT NULL,
    mode character varying(20) DEFAULT 'cash'::character varying NOT NULL,
    reference character varying(80),
    received_from character varying(150),
    received_by character varying(128),
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    period_label character varying(40),
    remarks text,
    cancelled_at timestamp with time zone,
    cancelled_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    academic_year character varying(7),
    campus_id character varying(50),
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_receipts FORCE ROW LEVEL SECURITY;


--
-- Name: fee_refunds; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_refunds (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    agreement_id character varying(40),
    receipt_id character varying(40),
    head_id character varying(40),
    amount numeric(14,2) NOT NULL,
    reason text,
    status character varying(20) DEFAULT 'requested'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'fee.refund'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    paid_at timestamp with time zone,
    paid_by character varying(128),
    requested_by character varying(128),
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_refunds FORCE ROW LEVEL SECURITY;


--
-- Name: fee_structure_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_structure_lines (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    structure_id character varying(40) NOT NULL,
    head_id character varying(40) NOT NULL,
    amount numeric(14,2) DEFAULT '0'::double precision NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    currency_code character varying(3) DEFAULT 'INR'::character varying NOT NULL
);

ALTER TABLE ONLY public.fee_structure_lines FORCE ROW LEVEL SECURITY;


--
-- Name: fee_structures; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fee_structures (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(60) NOT NULL,
    name character varying(120) NOT NULL,
    programme_id character varying(20),
    campus_id character varying(50),
    academic_year character varying(7),
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    effective_from date,
    effective_to date,
    superseded_by_id character varying(40)
);

ALTER TABLE ONLY public.fee_structures FORCE ROW LEVEL SECURITY;


--
-- Name: firmware_releases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.firmware_releases (
    id character varying(36) NOT NULL,
    version character varying(32) NOT NULL,
    flutter_version character varying(32) DEFAULT ''::character varying NOT NULL,
    filename character varying(255) NOT NULL,
    sha256 character varying(64) NOT NULL,
    release_notes text DEFAULT ''::text NOT NULL,
    force boolean DEFAULT true NOT NULL,
    rollout_percentage integer DEFAULT 0 NOT NULL,
    status character varying(20) DEFAULT 'staged'::character varying NOT NULL,
    created_by character varying(128) DEFAULT ''::character varying NOT NULL,
    activated_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_firmware_releases_rollout CHECK (((rollout_percentage >= 0) AND (rollout_percentage <= 100))),
    CONSTRAINT ck_firmware_releases_status CHECK (((status)::text = ANY (ARRAY[('staged'::character varying)::text, ('active'::character varying)::text, ('superseded'::character varying)::text, ('rolled_back'::character varying)::text])))
);

ALTER TABLE ONLY public.firmware_releases FORCE ROW LEVEL SECURITY;


--
-- Name: grade_bands; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.grade_bands (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    grade_scale_id character varying(40) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(80) NOT NULL,
    min_percentage double precision NOT NULL,
    max_percentage double precision NOT NULL,
    grade_point double precision,
    is_passing boolean DEFAULT false NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.grade_bands FORCE ROW LEVEL SECURITY;


--
-- Name: grade_scales; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.grade_scales (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(60) NOT NULL,
    name character varying(120) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(40),
    passing_percentage double precision DEFAULT '33'::double precision NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.grade_scales FORCE ROW LEVEL SECURITY;


--
-- Name: idempotency_keys; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.idempotency_keys (
    institution_id character varying(20) NOT NULL,
    key character varying(128) NOT NULL,
    endpoint character varying(128) NOT NULL,
    request_hash character varying(64) NOT NULL,
    status_code integer,
    response_body jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.idempotency_keys FORCE ROW LEVEL SECURITY;


--
-- Name: institution_clients; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_clients (
    institution_id character varying(20) NOT NULL,
    client_code character varying(30) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    priority integer DEFAULT 5 NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.institution_clients FORCE ROW LEVEL SECURITY;


--
-- Name: institution_domains; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_domains (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    domain character varying(253) NOT NULL,
    is_primary boolean DEFAULT false NOT NULL,
    verified_at timestamp with time zone,
    tls_status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_institution_domains_tls_status CHECK (((tls_status)::text = ANY (ARRAY[('pending'::character varying)::text, ('issued'::character varying)::text, ('failed'::character varying)::text])))
);

ALTER TABLE ONLY public.institution_domains FORCE ROW LEVEL SECURITY;


--
-- Name: institution_function_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_function_overrides (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    client_code character varying(30) NOT NULL,
    function_code character varying(60) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.institution_function_overrides FORCE ROW LEVEL SECURITY;


--
-- Name: institution_modules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_modules (
    institution_id character varying(20) NOT NULL,
    module_code character varying(40) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    plan_code character varying(40),
    config jsonb DEFAULT '{}'::jsonb NOT NULL,
    activated_at timestamp with time zone DEFAULT now() NOT NULL,
    disabled_at timestamp with time zone,
    expires_at timestamp with time zone,
    access_mode character varying(20) DEFAULT 'active'::character varying NOT NULL,
    CONSTRAINT ck_institution_modules_access_mode CHECK (((access_mode)::text = ANY (ARRAY[('active'::character varying)::text, ('grace_read_only'::character varying)::text, ('disabled'::character varying)::text]))),
    CONSTRAINT ck_institution_modules_ck_institution_modules_plan_code CHECK (((plan_code IS NULL) OR ((plan_code)::text = ANY (ARRAY[('campus_core'::character varying)::text, ('smart_campus'::character varying)::text, ('campus_enterprise'::character varying)::text])))),
    CONSTRAINT ck_institution_modules_enabled_sync CHECK ((enabled = ((access_mode)::text = 'active'::text)))
);

ALTER TABLE ONLY public.institution_modules FORCE ROW LEVEL SECURITY;


--
-- Name: institution_persona_presence; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_persona_presence (
    institution_id character varying(20) NOT NULL,
    persona character varying(30) NOT NULL,
    present boolean DEFAULT true NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.institution_persona_presence FORCE ROW LEVEL SECURITY;


--
-- Name: institution_role_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_role_permissions (
    institution_id character varying(20) NOT NULL,
    role_key character varying(40) NOT NULL,
    permission character varying(60) NOT NULL,
    allowed boolean DEFAULT true NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.institution_role_permissions FORCE ROW LEVEL SECURITY;


--
-- Name: institution_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_roles (
    institution_id character varying(20) NOT NULL,
    role_key character varying(40) NOT NULL,
    name character varying(80) NOT NULL,
    description text,
    scope_class character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    is_system boolean DEFAULT false NOT NULL,
    rank integer DEFAULT 0 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by character varying(128),
    updated_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    axis character varying(40),
    use_static_floor boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_institution_roles_ck_institution_roles_scope_class CHECK (((scope_class)::text = ANY (ARRAY[('self'::character varying)::text, ('class'::character varying)::text, ('department'::character varying)::text, ('program'::character varying)::text, ('campus'::character varying)::text, ('institution'::character varying)::text, ('platform'::character varying)::text])))
);

ALTER TABLE ONLY public.institution_roles FORCE ROW LEVEL SECURITY;


--
-- Name: institution_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_settings (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(40),
    key character varying(80) NOT NULL,
    value jsonb NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.institution_settings FORCE ROW LEVEL SECURITY;


--
-- Name: institution_user_group_members; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_user_group_members (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    group_id character varying(40) NOT NULL,
    user_id character varying(128) NOT NULL,
    added_by character varying(128),
    added_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.institution_user_group_members FORCE ROW LEVEL SECURITY;


--
-- Name: institution_user_group_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_user_group_roles (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    group_id character varying(40) NOT NULL,
    role_key character varying(40) NOT NULL,
    scope_type character varying(20),
    scope_id character varying(64),
    granted_by character varying(128),
    granted_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.institution_user_group_roles FORCE ROW LEVEL SECURITY;


--
-- Name: institution_user_groups; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institution_user_groups (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    group_key character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    description character varying(500),
    is_active boolean DEFAULT true NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.institution_user_groups FORCE ROW LEVEL SECURITY;


--
-- Name: institutions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.institutions (
    id character varying(20) NOT NULL,
    name character varying(150) NOT NULL,
    code character varying(20),
    domain character varying(100),
    status character varying(20) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    slug character varying(40) NOT NULL,
    timezone character varying(50) DEFAULT 'Asia/Kolkata'::character varying NOT NULL,
    isolation_mode character varying(10) DEFAULT 'pool'::character varying NOT NULL,
    legal_name character varying(255) DEFAULT ''::character varying NOT NULL,
    display_name character varying(120) DEFAULT ''::character varying NOT NULL,
    institution_type character varying(20) DEFAULT 'college'::character varying NOT NULL,
    affiliation_board character varying(120),
    affiliation_code character varying(40),
    address_line1 character varying(200),
    address_line2 character varying(200),
    city character varying(100),
    state character varying(100),
    postal_code character varying(20),
    country character varying(60) DEFAULT 'IN'::character varying NOT NULL,
    contact_email character varying(255),
    contact_phone character varying(40),
    fiscal_year_start_month integer DEFAULT 7 NOT NULL,
    progression_rule character varying(20) DEFAULT 'annual_grade'::character varying NOT NULL,
    entitlement_version integer DEFAULT 1 NOT NULL,
    CONSTRAINT ck_institutions_fiscal_month CHECK (((fiscal_year_start_month >= 1) AND (fiscal_year_start_month <= 12))),
    CONSTRAINT ck_institutions_isolation_mode CHECK (((isolation_mode)::text = ANY (ARRAY[('pool'::character varying)::text, ('dedicated'::character varying)::text]))),
    CONSTRAINT ck_institutions_progression_rule CHECK (((progression_rule)::text = ANY (ARRAY[('annual_grade'::character varying)::text, ('credit_based'::character varying)::text]))),
    CONSTRAINT ck_institutions_slug_format CHECK (((slug)::text ~ '^[a-z][a-z0-9-]{2,31}$'::text)),
    CONSTRAINT ck_institutions_status CHECK (((status)::text = ANY (ARRAY[('provisioning'::character varying)::text, ('configuring'::character varying)::text, ('validating'::character varying)::text, ('active'::character varying)::text, ('suspended'::character varying)::text, ('exiting'::character varying)::text, ('archived'::character varying)::text]))),
    CONSTRAINT ck_institutions_type CHECK (((institution_type)::text = ANY (ARRAY[('k12'::character varying)::text, ('college'::character varying)::text, ('university'::character varying)::text, ('coaching'::character varying)::text])))
);


--
-- Name: keystore_keys; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.keystore_keys (
    key_id character varying(128) NOT NULL,
    user_id character varying(128) NOT NULL,
    public_key character varying NOT NULL,
    platform character varying(20),
    status character varying(20) NOT NULL,
    enrolled_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: lab_experiments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.lab_experiments (
    id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    regulation_id character varying(20) NOT NULL,
    week_number integer NOT NULL,
    title character varying(300) NOT NULL,
    description text,
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.lab_experiments FORCE ROW LEVEL SECURITY;


--
-- Name: leave_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.leave_requests (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    leave_type character varying(10) NOT NULL,
    from_date date NOT NULL,
    to_date date NOT NULL,
    days integer NOT NULL,
    reason text NOT NULL,
    substitute_faculty_id character varying(128),
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    reviewed_by character varying(128),
    reviewed_at timestamp with time zone,
    review_comment text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    applicant_type character varying(10) DEFAULT 'faculty'::character varying NOT NULL,
    CONSTRAINT ck_leave_requests_ck_leave_requests_dates CHECK ((from_date <= to_date)),
    CONSTRAINT ck_leave_requests_ck_leave_requests_status CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('approved'::character varying)::text, ('rejected'::character varying)::text, ('cancelled'::character varying)::text]))),
    CONSTRAINT ck_leave_requests_ck_leave_requests_type CHECK (((leave_type)::text = ANY (ARRAY[('CL'::character varying)::text, ('SL'::character varying)::text, ('EL'::character varying)::text, ('OD'::character varying)::text])))
);

ALTER TABLE ONLY public.leave_requests FORCE ROW LEVEL SECURITY;


--
-- Name: media_push_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.media_push_sessions (
    id character varying(36) NOT NULL,
    title character varying(255) NOT NULL,
    media_url character varying(2048) NOT NULL,
    media_type character varying(20) NOT NULL,
    display_duration_seconds integer,
    target_config json NOT NULL,
    schedule_config json,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    created_by character varying(128) NOT NULL,
    next_fire_at timestamp with time zone,
    last_fired_at timestamp with time zone,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.media_push_sessions FORCE ROW LEVEL SECURITY;


--
-- Name: module_seats; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.module_seats (
    institution_id character varying(20) NOT NULL,
    user_id character varying(40) NOT NULL,
    module_code character varying(40) NOT NULL,
    assigned_by character varying(128),
    assigned_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.module_seats FORCE ROW LEVEL SECURITY;


--
-- Name: notification_audience; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_audience (
    notification_id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    target_spec json,
    total_count integer NOT NULL,
    snapshot_hash character varying(64),
    snapshot_taken_at timestamp without time zone NOT NULL
);

ALTER TABLE ONLY public.notification_audience FORCE ROW LEVEL SECURITY;


--
-- Name: notification_audience_members; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_audience_members (
    id character varying(36) NOT NULL,
    notification_id character varying(36) NOT NULL,
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.notification_audience_members FORCE ROW LEVEL SECURITY;


--
-- Name: notification_channels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_channels (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(40),
    event character varying(60) NOT NULL,
    channel character varying(20) DEFAULT 'app'::character varying NOT NULL,
    is_enabled boolean DEFAULT true NOT NULL,
    template_id character varying(80),
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.notification_channels FORCE ROW LEVEL SECURITY;


--
-- Name: notification_deliveries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_deliveries (
    id character varying(36) NOT NULL,
    notification_id character varying(36) NOT NULL,
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    ws_status character varying(20) DEFAULT 'pending'::character varying,
    fcm_status character varying(20) DEFAULT 'pending'::character varying,
    board_status character varying(20) DEFAULT 'pending'::character varying,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    channels json,
    acknowledged boolean DEFAULT false NOT NULL,
    acknowledged_at timestamp without time zone,
    read boolean DEFAULT false NOT NULL,
    read_at timestamp without time zone,
    dismissed boolean DEFAULT false NOT NULL,
    dismissed_at timestamp without time zone,
    first_delivered_at timestamp without time zone,
    error text,
    CONSTRAINT ck_notification_deliveries_ck_deliveries_board_status CHECK (((board_status)::text = ANY (ARRAY[('pending'::character varying)::text, ('delivered'::character varying)::text, ('failed'::character varying)::text]))),
    CONSTRAINT ck_notification_deliveries_ck_deliveries_fcm_status CHECK (((fcm_status)::text = ANY (ARRAY[('pending'::character varying)::text, ('delivered'::character varying)::text, ('failed'::character varying)::text]))),
    CONSTRAINT ck_notification_deliveries_ck_deliveries_ws_status CHECK (((ws_status)::text = ANY (ARRAY[('pending'::character varying)::text, ('delivered'::character varying)::text, ('failed'::character varying)::text])))
);

ALTER TABLE ONLY public.notification_deliveries FORCE ROW LEVEL SECURITY;


--
-- Name: notification_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_metrics (
    notification_id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    sent_count integer DEFAULT 0,
    ws_delivered integer DEFAULT 0,
    fcm_sent integer DEFAULT 0,
    fcm_delivered integer DEFAULT 0,
    read_count integer DEFAULT 0,
    ack_count integer DEFAULT 0,
    dismiss_count integer DEFAULT 0,
    updated_at timestamp without time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.notification_metrics FORCE ROW LEVEL SECURITY;


--
-- Name: notification_preferences; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_preferences (
    id character varying(36) NOT NULL,
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    channel character varying(10) NOT NULL,
    priority_min character varying(3) DEFAULT 'P3'::character varying NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_preferences_channel CHECK (((channel)::text = ANY (ARRAY[('ws'::character varying)::text, ('fcm'::character varying)::text, ('email'::character varying)::text]))),
    CONSTRAINT ck_preferences_priority_min CHECK (((priority_min)::text = ANY (ARRAY[('P1'::character varying)::text, ('P2'::character varying)::text, ('P3'::character varying)::text])))
);

ALTER TABLE ONLY public.notification_preferences FORCE ROW LEVEL SECURITY;


--
-- Name: notifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notifications (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    source_type character varying(20) NOT NULL,
    notification_type character varying(20) NOT NULL,
    priority character varying(3) DEFAULT 'P3'::character varying NOT NULL,
    severity integer,
    status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    title character varying(255),
    body text,
    target_spec json,
    audience_count integer,
    audience_hash character varying(64),
    requires_acknowledgement boolean DEFAULT false NOT NULL,
    created_by character varying(128),
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    scheduled_at timestamp without time zone,
    expires_at timestamp without time zone,
    CONSTRAINT ck_notifications_notification_type CHECK (((notification_type)::text = ANY (ARRAY[('broadcast'::character varying)::text, ('emergency'::character varying)::text, ('attendance'::character varying)::text, ('academic'::character varying)::text, ('placement'::character varying)::text, ('system'::character varying)::text, ('chat'::character varying)::text]))),
    CONSTRAINT ck_notifications_priority CHECK (((priority)::text = ANY (ARRAY[('P1'::character varying)::text, ('P2'::character varying)::text, ('P3'::character varying)::text]))),
    CONSTRAINT ck_notifications_source_type CHECK (((source_type)::text = ANY (ARRAY[('admin'::character varying)::text, ('system'::character varying)::text, ('attendance'::character varying)::text, ('academic'::character varying)::text, ('placement'::character varying)::text, ('emergency'::character varying)::text]))),
    CONSTRAINT ck_notifications_status CHECK (((status)::text = ANY (ARRAY[('DRAFT'::character varying)::text, ('SCHEDULED'::character varying)::text, ('DISPATCHING'::character varying)::text, ('ACTIVE'::character varying)::text, ('EXPIRED'::character varying)::text, ('ARCHIVED'::character varying)::text])))
);

ALTER TABLE ONLY public.notifications FORCE ROW LEVEL SECURITY;


--
-- Name: otp_verifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.otp_verifications (
    id bigint NOT NULL,
    user_id character varying(128),
    otp_hash character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    verified_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: otp_verifications_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.otp_verifications_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: otp_verifications_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.otp_verifications_id_seq OWNED BY public.otp_verifications.id;


--
-- Name: period_grids; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.period_grids (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(50),
    is_default boolean DEFAULT false NOT NULL,
    source character varying(20) DEFAULT 'backfill'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_period_grids_scope_type CHECK (((scope_type)::text = ANY (ARRAY[('institution'::character varying)::text, ('campus'::character varying)::text, ('department'::character varying)::text, ('program'::character varying)::text]))),
    CONSTRAINT ck_period_grids_source CHECK (((source)::text = ANY (ARRAY[('backfill'::character varying)::text, ('configured'::character varying)::text])))
);

ALTER TABLE ONLY public.period_grids FORCE ROW LEVEL SECURITY;


--
-- Name: periods; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.periods (
    id bigint NOT NULL,
    grid_id character varying(64) NOT NULL,
    period_number integer NOT NULL,
    label character varying(100) NOT NULL,
    start_time time without time zone NOT NULL,
    end_time time without time zone NOT NULL,
    kind character varying(20) DEFAULT 'class'::character varying NOT NULL,
    sort_order integer NOT NULL,
    slot_definition_id integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_periods_kind CHECK (((kind)::text = ANY (ARRAY[('class'::character varying)::text, ('break'::character varying)::text, ('lab'::character varying)::text]))),
    CONSTRAINT ck_periods_time_order CHECK ((start_time < end_time))
);

ALTER TABLE ONLY public.periods FORCE ROW LEVEL SECURITY;


--
-- Name: periods_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.periods ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.periods_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: plan_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.plan_definitions (
    code character varying(40) NOT NULL,
    name character varying(120) NOT NULL,
    description character varying(500),
    modules_json text DEFAULT '[]'::text NOT NULL,
    quotas_json text DEFAULT '{}'::text NOT NULL,
    feature_flags_json text DEFAULT '{}'::text NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: platform_admins; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.platform_admins (
    id character varying(40) NOT NULL,
    email character varying(255) NOT NULL,
    firebase_uid character varying(128) NOT NULL,
    name character varying(150) NOT NULL,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    mfa_enrolled boolean DEFAULT false NOT NULL,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_platform_admins_ck_platform_admins_status CHECK (((status)::text = ANY (ARRAY[('active'::character varying)::text, ('suspended'::character varying)::text])))
);


--
-- Name: platform_audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.platform_audit_events (
    id character varying(40) NOT NULL,
    actor_id character varying(128) NOT NULL,
    actor_email character varying(255),
    institution_id character varying(20),
    action character varying(60) NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.platform_audit_events FORCE ROW LEVEL SECURITY;


--
-- Name: programs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.programs (
    id character varying(20) NOT NULL,
    department_id character varying NOT NULL,
    name character varying(150) NOT NULL,
    code character varying(20),
    duration_years integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.programs FORCE ROW LEVEL SECURITY;


--
-- Name: regulations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.regulations (
    id character varying(20) NOT NULL,
    code character varying(10) NOT NULL,
    name character varying(100) NOT NULL,
    institution_id character varying(20) NOT NULL,
    effective_year integer NOT NULL,
    total_credits integer DEFAULT 160 NOT NULL,
    min_attendance_pct integer DEFAULT 75 NOT NULL,
    condonation_min_pct integer DEFAULT 65 NOT NULL,
    duration_years integer DEFAULT 4 NOT NULL,
    max_years integer DEFAULT 8 NOT NULL,
    grading_scale json,
    min_cgpa double precision DEFAULT '5'::double precision NOT NULL,
    program character varying(50),
    created_at timestamp without time zone NOT NULL
);

ALTER TABLE ONLY public.regulations FORCE ROW LEVEL SECURITY;


--
-- Name: report_column_defs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.report_column_defs (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    report_code character varying(80) NOT NULL,
    column_key character varying(60) NOT NULL,
    label character varying(150) NOT NULL,
    source_field character varying(60),
    formula text,
    data_type character varying(20) DEFAULT 'string'::character varying NOT NULL,
    group_name character varying(60),
    width integer DEFAULT 120 NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    is_total boolean DEFAULT false NOT NULL,
    is_visible boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.report_column_defs FORCE ROW LEVEL SECURITY;


--
-- Name: report_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.report_definitions (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(80) NOT NULL,
    name character varying(150) NOT NULL,
    description text,
    module_code character varying(40) DEFAULT 'admin_console'::character varying NOT NULL,
    entity character varying(60) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(40),
    default_columns jsonb DEFAULT '[]'::jsonb NOT NULL,
    default_filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.report_definitions FORCE ROW LEVEL SECURITY;


--
-- Name: report_saved_views; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.report_saved_views (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    report_code character varying(80) NOT NULL,
    user_id character varying(128),
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(40),
    name character varying(120) NOT NULL,
    visible_columns jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.report_saved_views FORCE ROW LEVEL SECURITY;


--
-- Name: report_templates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.report_templates (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    report_code character varying(80) NOT NULL,
    renderer character varying(30) DEFAULT 'json'::character varying NOT NULL,
    template_ref character varying(255),
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.report_templates FORCE ROW LEVEL SECURITY;


--
-- Name: resources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.resources (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    file_name character varying(512) NOT NULL,
    storage_path character varying(1024) NOT NULL,
    file_size bigint NOT NULL,
    mime_type character varying(128) NOT NULL,
    sha256_hash character varying(64) NOT NULL,
    scope character varying(20) NOT NULL,
    allowed_sections text,
    security_status character varying(20) NOT NULL,
    is_active boolean NOT NULL,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    subject_code character varying(50),
    section_id character varying(50)
);

ALTER TABLE ONLY public.resources FORCE ROW LEVEL SECURITY;


--
-- Name: role_bundles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.role_bundles (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(60) NOT NULL,
    name character varying(160) NOT NULL,
    capabilities_json text DEFAULT '[]'::text NOT NULL,
    is_system boolean DEFAULT false NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.role_bundles FORCE ROW LEVEL SECURITY;


--
-- Name: role_capabilities; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.role_capabilities (
    institution_id character varying(20) NOT NULL,
    persona character varying(30) NOT NULL,
    capability character varying(60) NOT NULL,
    allowed boolean NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.role_capabilities FORCE ROW LEVEL SECURITY;


--
-- Name: role_capability_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.role_capability_overrides (
    institution_id character varying(20) NOT NULL,
    role_key character varying(40) NOT NULL,
    capability character varying(60) NOT NULL,
    allowed boolean DEFAULT false NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.role_capability_overrides FORCE ROW LEVEL SECURITY;


--
-- Name: room_spaces; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.room_spaces (
    id character varying(50) NOT NULL,
    room_id character varying(50) NOT NULL,
    space_name character varying(20) NOT NULL,
    capacity integer DEFAULT 40 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.room_spaces FORCE ROW LEVEL SECURITY;


--
-- Name: rooms; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rooms (
    id character varying(50) NOT NULL,
    institution_id character varying(20) NOT NULL,
    room_number character varying(20) NOT NULL,
    building character varying(100),
    floor character varying(20),
    campus_id character varying(50),
    latitude double precision,
    longitude double precision,
    geofence_radius integer NOT NULL,
    status character varying(20) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    department_id character varying(20),
    room_type character varying(10) DEFAULT 'class'::character varying,
    capacity integer DEFAULT 60 NOT NULL,
    CONSTRAINT ck_room_status CHECK (((status)::text = ANY (ARRAY[('active'::character varying)::text, ('maintenance'::character varying)::text, ('disabled'::character varying)::text])))
);

ALTER TABLE ONLY public.rooms FORCE ROW LEVEL SECURITY;


--
-- Name: scope_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.scope_assignments (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    user_id character varying(40) NOT NULL,
    scope_node_id character varying(40) NOT NULL,
    bundle_id character varying(40) NOT NULL,
    inherit boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.scope_assignments FORCE ROW LEVEL SECURITY;


--
-- Name: scope_nodes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.scope_nodes (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    parent_id character varying(40),
    code character varying(60) NOT NULL,
    name character varying(160) NOT NULL,
    kind character varying(30) DEFAULT 'unit'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    campus_id character varying(50),
    department_id character varying(50),
    program_id character varying(50),
    section_id character varying(50)
);

ALTER TABLE ONLY public.scope_nodes FORCE ROW LEVEL SECURITY;


--
-- Name: security_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.security_events (
    id bigint NOT NULL,
    institution_id character varying(20) NOT NULL,
    event_type character varying(50) NOT NULL,
    severity character varying(20) NOT NULL,
    user_id character varying(128),
    ip_address character varying(45),
    device_fingerprint character varying(255),
    event_metadata json,
    "timestamp" timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_severity_level CHECK (((severity)::text = ANY (ARRAY[('info'::character varying)::text, ('warning'::character varying)::text, ('critical'::character varying)::text])))
);

ALTER TABLE ONLY public.security_events FORCE ROW LEVEL SECURITY;


--
-- Name: security_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.security_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: security_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.security_events_id_seq OWNED BY public.security_events.id;


--
-- Name: session_attendees; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.session_attendees (
    id character varying(32) NOT NULL,
    session_id character varying(36) NOT NULL,
    student_id character varying(128) NOT NULL,
    student_name character varying(255),
    status character varying(20) DEFAULT 'PRESENT'::character varying NOT NULL,
    recorded_at timestamp without time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.session_attendees FORCE ROW LEVEL SECURITY;


--
-- Name: slot_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.slot_definitions (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    period_number integer NOT NULL,
    period_name character varying(100) NOT NULL,
    start_time time without time zone NOT NULL,
    end_time time without time zone NOT NULL,
    is_break boolean DEFAULT false NOT NULL,
    slot_type character varying(30) DEFAULT 'regular'::character varying NOT NULL,
    sort_order integer NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    updated_at timestamp without time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_slot_definitions_slot_type CHECK (((slot_type)::text = ANY (ARRAY[('regular'::character varying)::text, ('break'::character varying)::text, ('lab'::character varying)::text]))),
    CONSTRAINT ck_slot_definitions_time_order CHECK ((start_time < end_time))
);

ALTER TABLE ONLY public.slot_definitions FORCE ROW LEVEL SECURITY;


--
-- Name: slot_definitions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.slot_definitions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: slot_definitions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.slot_definitions_id_seq OWNED BY public.slot_definitions.id;


--
-- Name: sms_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sms_messages (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    phone character varying(20) NOT NULL,
    body text NOT NULL,
    event character varying(60),
    campaign_id character varying(60),
    recipient_user_id character varying(128),
    status character varying(20) DEFAULT 'queued'::character varying NOT NULL,
    provider character varying(40),
    provider_message_id character varying(120),
    error text,
    segments integer,
    queued_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    delivered_at timestamp with time zone,
    failed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.sms_messages FORCE ROW LEVEL SECURITY;


--
-- Name: stored_notifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stored_notifications (
    id character varying(36) NOT NULL,
    user_id character varying(128) NOT NULL,
    notification_id character varying(36),
    type character varying(50) NOT NULL,
    priority character varying(3),
    notification_type character varying(20),
    severity integer,
    requires_acknowledgement boolean DEFAULT false NOT NULL,
    acknowledged boolean DEFAULT false NOT NULL,
    acknowledged_at timestamp without time zone,
    event_id character varying(36),
    title character varying(255),
    body text,
    data json,
    read boolean DEFAULT false NOT NULL,
    read_at timestamp without time zone,
    dismissed boolean DEFAULT false NOT NULL,
    dismissed_at timestamp without time zone,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.stored_notifications FORCE ROW LEVEL SECURITY;


--
-- Name: student_additional_info; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_additional_info (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    nationality character varying(60),
    mother_tongue character varying(60),
    religion character varying(60),
    caste_category character varying(60),
    caste character varying(60),
    aadhaar_card_no character varying(20),
    pan_ration_card_no character varying(20),
    father_aadhaar_no character varying(20),
    mother_aadhaar_no character varying(20),
    mother_bank_acc_no character varying(30),
    bank_name character varying(120),
    apaar_id character varying(30),
    ifsc_code character varying(20),
    bank_branch character varying(120),
    primary_admn_no character varying(40),
    previous_school_class character varying(60),
    place_of_birth character varying(120),
    district character varying(80),
    taluka character varying(80),
    country character varying(80),
    house character varying(80),
    second_language character varying(60),
    third_language character varying(60),
    identification_mark_1 character varying(200),
    identification_mark_2 character varying(200),
    child_id character varying(40),
    pen_no character varying(40),
    ncc_no character varying(40),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_additional_info FORCE ROW LEVEL SECURITY;


--
-- Name: student_addresses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_addresses (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    kind character varying(20) NOT NULL,
    house_no character varying(50),
    street character varying(200),
    city character varying(80),
    state_name character varying(80),
    country character varying(80),
    pincode character varying(12),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_addresses FORCE ROW LEVEL SECURITY;


--
-- Name: student_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_documents (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    received_on date,
    document_title character varying(80),
    doc_type character varying(80),
    received_by character varying(128),
    doc_location character varying(120),
    collected_by character varying(128),
    remarks text,
    attachment_key character varying(500),
    attachment_name character varying(255),
    size_bytes integer,
    returned_on date,
    returned_by character varying(128),
    signature_thumb_taken boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    verified_at timestamp with time zone,
    verified_by character varying(128)
);

ALTER TABLE ONLY public.student_documents FORCE ROW LEVEL SECURITY;


--
-- Name: student_family_photos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_family_photos (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    attachment_key character varying(500),
    attachment_name character varying(255),
    content_type character varying(100),
    size_bytes integer,
    sha256 character varying(64),
    caption text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_family_photos FORCE ROW LEVEL SECURITY;


--
-- Name: student_guardians; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_guardians (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    relation character varying(30),
    name character varying(150) NOT NULL,
    occupation character varying(80),
    qualification character varying(120),
    annual_income numeric(14,2),
    mobile_phone character varying(20),
    land_phone character varying(20),
    email character varying(255),
    pancard_no character varying(20),
    is_primary boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_guardians FORCE ROW LEVEL SECURITY;


--
-- Name: student_illness_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_illness_records (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    recorded_on date,
    recorded_at time without time zone,
    reported_by character varying(120),
    illness_details text,
    treatment_details text,
    further_details text,
    attachments json,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_illness_records FORCE ROW LEVEL SECURITY;


--
-- Name: student_medical_notes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_medical_notes (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_medical_notes FORCE ROW LEVEL SECURITY;


--
-- Name: student_medical_observations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_medical_observations (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    observed_on date,
    obs_type character varying(80),
    result character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_medical_observations FORCE ROW LEVEL SECURITY;


--
-- Name: student_notes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_notes (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    note_text text NOT NULL,
    recorded_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_notes FORCE ROW LEVEL SECURITY;


--
-- Name: student_office_flags; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_office_flags (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    particular character varying(200),
    kind character varying(20) DEFAULT 'approval'::character varying NOT NULL,
    approved boolean DEFAULT false NOT NULL,
    approval_date date,
    issued_date date,
    collected boolean DEFAULT false NOT NULL,
    collected_date date,
    remarks text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_office_flags FORCE ROW LEVEL SECURITY;


--
-- Name: student_office_use; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_office_use (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    admission_status character varying(40),
    hostel_allotted boolean DEFAULT false NOT NULL,
    transport_allotted boolean DEFAULT false NOT NULL,
    bus_route character varying(120),
    stage character varying(80),
    special_care text,
    declaration text,
    special_observations text,
    special_instructions text,
    fee_adjustments text,
    remarks json,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_office_use FORCE ROW LEVEL SECURITY;


--
-- Name: student_profiles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.student_profiles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: student_profiles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.student_profiles_id_seq OWNED BY public.student_profiles.id;


--
-- Name: student_promotions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_promotions (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    from_section_id character varying(50),
    to_section_id character varying(50),
    from_programme_id character varying(20),
    to_programme_id character varying(20),
    from_academic_year character varying(7),
    to_academic_year character varying(7),
    new_roll_number character varying(30),
    status character varying(20) DEFAULT 'proposed'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'student.promotion'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    reason text,
    applied_at timestamp with time zone,
    applied_by character varying(128),
    requested_by character varying(128),
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.student_promotions FORCE ROW LEVEL SECURITY;


--
-- Name: student_siblings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_siblings (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    admission_id character varying(40) NOT NULL,
    student_id character varying(128),
    name character varying(150) NOT NULL,
    relation character varying(60),
    course_studying character varying(120),
    institution character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);

ALTER TABLE ONLY public.student_siblings FORCE ROW LEVEL SECURITY;


--
-- Name: student_topic_bookmarks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_topic_bookmarks (
    id character varying(36) NOT NULL,
    student_id character varying(128) NOT NULL,
    topic_id character varying(36) NOT NULL,
    status character varying(20) DEFAULT 'not_started'::character varying NOT NULL,
    note text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.student_topic_bookmarks FORCE ROW LEVEL SECURITY;


--
-- Name: student_transfers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_transfers (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    kind character varying(30) DEFAULT 'section'::character varying NOT NULL,
    from_section_id character varying(50),
    to_section_id character varying(50),
    from_programme_id character varying(20),
    to_programme_id character varying(20),
    effective_from date,
    status character varying(20) DEFAULT 'requested'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'student.transfer'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    reason text,
    applied_at timestamp with time zone,
    applied_by character varying(128),
    requested_by character varying(128),
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.student_transfers FORCE ROW LEVEL SECURITY;


--
-- Name: student_withdrawals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_withdrawals (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    student_id character varying(128) NOT NULL,
    category character varying(40) DEFAULT 'other'::character varying NOT NULL,
    reason text,
    last_day character varying(20),
    status character varying(20) DEFAULT 'requested'::character varying NOT NULL,
    workflow_code character varying(80) DEFAULT 'student.withdrawal'::character varying NOT NULL,
    workflow_instance_id character varying(40),
    applied_at timestamp with time zone,
    applied_by character varying(128),
    requested_by character varying(128),
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.student_withdrawals FORCE ROW LEVEL SECURITY;


--
-- Name: subject_syllabi; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.subject_syllabi (
    id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    regulation_id character varying(20) NOT NULL,
    subject_type character varying(30) DEFAULT 'theory'::character varying NOT NULL,
    year integer NOT NULL,
    semester integer NOT NULL,
    semester_number integer NOT NULL,
    lectures_per_week integer DEFAULT 0 NOT NULL,
    tutorials_per_week integer DEFAULT 0 NOT NULL,
    practicals_per_week integer DEFAULT 0 NOT NULL,
    credits double precision DEFAULT '0'::double precision NOT NULL,
    max_marks_internal integer DEFAULT 40 NOT NULL,
    max_marks_external integer DEFAULT 60 NOT NULL,
    is_mandatory_noncredit boolean DEFAULT false NOT NULL,
    is_elective boolean DEFAULT false NOT NULL,
    elective_pool character varying(30),
    introduction text,
    prerequisites text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.subject_syllabi FORCE ROW LEVEL SECURITY;


--
-- Name: subject_textbooks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.subject_textbooks (
    id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    regulation_id character varying(20) NOT NULL,
    book_type character varying(20) DEFAULT 'textbook'::character varying NOT NULL,
    serial_number integer DEFAULT 1 NOT NULL,
    title character varying(500) NOT NULL,
    authors character varying(500),
    publisher character varying(200),
    edition character varying(50),
    url character varying(1000),
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.subject_textbooks FORCE ROW LEVEL SECURITY;


--
-- Name: syllabus_topics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.syllabus_topics (
    id character varying(36) NOT NULL,
    syllabus_unit_id character varying(36) NOT NULL,
    "position" integer NOT NULL,
    title text NOT NULL,
    hours integer,
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.syllabus_topics FORCE ROW LEVEL SECURITY;


--
-- Name: syllabus_units; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.syllabus_units (
    id character varying(36) NOT NULL,
    course_code character varying(20) NOT NULL,
    regulation_id character varying(20) NOT NULL,
    unit_number integer NOT NULL,
    title character varying(200) NOT NULL,
    topics json NOT NULL,
    hours integer,
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.syllabus_units FORCE ROW LEVEL SECURITY;


--
-- Name: tenant_api_tokens; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_api_tokens (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    name character varying(120) NOT NULL,
    token_prefix character varying(24) NOT NULL,
    token_hash character varying(64) NOT NULL,
    role_keys json DEFAULT '[]'::json NOT NULL,
    scope_type character varying(20),
    scope_id character varying(64),
    created_by character varying(128) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone,
    last_used_at timestamp with time zone,
    revoked_at timestamp with time zone
);

ALTER TABLE ONLY public.tenant_api_tokens FORCE ROW LEVEL SECURITY;


--
-- Name: tenant_audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_audit_events (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    actor_id character varying(128) NOT NULL,
    action character varying(60) NOT NULL,
    target_id character varying(128),
    detail json DEFAULT '{}'::json NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.tenant_audit_events FORCE ROW LEVEL SECURITY;


--
-- Name: tenant_handovers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_handovers (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    operator_user_id character varying(128) NOT NULL,
    firebase_uid character varying(128) NOT NULL,
    operator_email character varying(255) NOT NULL,
    onboarding_record_id character varying(40) NOT NULL,
    payload_sha256_ref character varying(64) NOT NULL,
    handed_over_by character varying(128) NOT NULL,
    delivered_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_tenant_handover_sha256 CHECK ((length((payload_sha256_ref)::text) = 64))
);

ALTER TABLE ONLY public.tenant_handovers FORCE ROW LEVEL SECURITY;


--
-- Name: tenant_onboarding_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_onboarding_records (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    supersedes_id character varying(40),
    payload_json jsonb NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    attestation_json jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_tenant_onboarding_record_sha256 CHECK ((length((payload_sha256)::text) = 64)),
    CONSTRAINT ck_tenant_onboarding_record_version CHECK ((version >= 1))
);

ALTER TABLE ONLY public.tenant_onboarding_records FORCE ROW LEVEL SECURITY;


--
-- Name: tenant_setup_drafts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_setup_drafts (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    mode character varying(20) DEFAULT 'new'::character varying NOT NULL,
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    config_json json DEFAULT '{}'::json NOT NULL,
    created_by character varying(128) NOT NULL,
    updated_by character varying(128) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    published_at timestamp with time zone
);

ALTER TABLE ONLY public.tenant_setup_drafts FORCE ROW LEVEL SECURITY;


--
-- Name: time_patterns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.time_patterns (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    scope_type character varying(20) DEFAULT 'institution'::character varying NOT NULL,
    scope_id character varying(50),
    working_days jsonb DEFAULT '[]'::jsonb NOT NULL,
    default_grid_id character varying(64),
    is_default boolean DEFAULT false NOT NULL,
    source character varying(20) DEFAULT 'convention'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_time_patterns_scope_type CHECK (((scope_type)::text = ANY (ARRAY[('institution'::character varying)::text, ('campus'::character varying)::text, ('department'::character varying)::text, ('program'::character varying)::text]))),
    CONSTRAINT ck_time_patterns_source CHECK (((source)::text = ANY (ARRAY[('observed'::character varying)::text, ('convention'::character varying)::text, ('confirmed'::character varying)::text])))
);

ALTER TABLE ONLY public.time_patterns FORCE ROW LEVEL SECURITY;


--
-- Name: timetable_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.timetable_overrides (
    id integer NOT NULL,
    slot_id integer NOT NULL,
    date date NOT NULL,
    faculty_id character varying(128) NOT NULL,
    room_id character varying(50),
    created_at timestamp without time zone NOT NULL,
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.timetable_overrides FORCE ROW LEVEL SECURITY;


--
-- Name: timetable_overrides_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.timetable_overrides_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: timetable_overrides_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.timetable_overrides_id_seq OWNED BY public.timetable_overrides.id;


--
-- Name: timetable_slots; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.timetable_slots (
    id integer NOT NULL,
    course_code character varying(20) NOT NULL,
    faculty_id character varying(128) NOT NULL,
    section_id character varying(50) NOT NULL,
    room_id character varying(50),
    slot_type character varying(30) NOT NULL,
    day_of_week integer NOT NULL,
    start_time time without time zone NOT NULL,
    end_time time without time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    space_id character varying(50),
    slot_definition_id integer,
    lab_group_id character varying(36),
    institution_id character varying(20) NOT NULL,
    CONSTRAINT ck_slot_day_of_week CHECK (((day_of_week >= 1) AND (day_of_week <= 7))),
    CONSTRAINT ck_slot_time_range CHECK ((start_time < end_time))
);

ALTER TABLE ONLY public.timetable_slots FORCE ROW LEVEL SECURITY;


--
-- Name: timetable_slots_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.timetable_slots_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: timetable_slots_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.timetable_slots_id_seq OWNED BY public.timetable_slots.id;


--
-- Name: timetable_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.timetable_versions (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    term_id character varying(64),
    grid_id character varying(64),
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    effective_from date,
    source_version_id character varying(64),
    created_by character varying(128),
    published_by character varying(128),
    published_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_timetable_versions_status CHECK (((status)::text = ANY ((ARRAY['draft'::character varying, 'published'::character varying, 'retired'::character varying])::text[])))
);

ALTER TABLE ONLY public.timetable_versions FORCE ROW LEVEL SECURITY;


--
-- Name: token_blacklist; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.token_blacklist (
    token_id character varying(255) NOT NULL,
    user_id character varying(128),
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone DEFAULT now() NOT NULL,
    reason character varying(255)
);


--
-- Name: topic_completions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.topic_completions (
    id character varying(36) NOT NULL,
    syllabus_unit_id character varying(36) NOT NULL,
    topic_index integer NOT NULL,
    faculty_id character varying(128) NOT NULL,
    section_id character varying(50) NOT NULL,
    course_code character varying(20) NOT NULL,
    is_completed boolean DEFAULT true NOT NULL,
    completed_at timestamp without time zone,
    session_id character varying(36),
    notes text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    topic_id character varying(36),
    institution_id character varying(20) NOT NULL
);

ALTER TABLE ONLY public.topic_completions FORCE ROW LEVEL SECURITY;


--
-- Name: used_nonces; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.used_nonces (
    id integer NOT NULL,
    scope character varying(50) NOT NULL,
    nonce character varying(128) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: used_nonces_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.used_nonces_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: used_nonces_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.used_nonces_id_seq OWNED BY public.used_nonces.id;


--
-- Name: user_campuses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_campuses (
    id character varying(32) NOT NULL,
    user_id character varying(128) NOT NULL,
    campus_id character varying(50) NOT NULL,
    institution_id character varying(20) NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by character varying(128)
);

ALTER TABLE ONLY public.user_campuses FORCE ROW LEVEL SECURITY;


--
-- Name: user_capability_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_capability_overrides (
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    permission character varying(60) NOT NULL,
    allowed boolean DEFAULT true NOT NULL,
    updated_by character varying(128),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.user_capability_overrides FORCE ROW LEVEL SECURITY;


--
-- Name: user_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_roles (
    id character varying(40) NOT NULL,
    user_id character varying(128) NOT NULL,
    institution_id character varying(20) NOT NULL,
    role_key character varying(40) NOT NULL,
    scope_type character varying(20),
    scope_id character varying(64),
    granted_by character varying(128),
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone,
    CONSTRAINT ck_user_roles_ck_user_roles_scope_type CHECK (((scope_type IS NULL) OR ((scope_type)::text = ANY (ARRAY[('department'::character varying)::text, ('section'::character varying)::text, ('program'::character varying)::text, ('campus'::character varying)::text]))))
);

ALTER TABLE ONLY public.user_roles FORCE ROW LEVEL SECURITY;


--
-- Name: webhook_deliveries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.webhook_deliveries (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    endpoint_id character varying(40) NOT NULL,
    event_type character varying(80) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    response_status integer,
    error text,
    duration_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    delivered_at timestamp with time zone
);

ALTER TABLE ONLY public.webhook_deliveries FORCE ROW LEVEL SECURITY;


--
-- Name: webhook_endpoints; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.webhook_endpoints (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    name character varying(120) NOT NULL,
    url character varying(500) NOT NULL,
    secret character varying(128) NOT NULL,
    events jsonb DEFAULT '[]'::jsonb NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.webhook_endpoints FORCE ROW LEVEL SECURITY;


--
-- Name: whatsapp_group_mappings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.whatsapp_group_mappings (
    id integer NOT NULL,
    institution_id character varying(20) NOT NULL,
    course_code character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    group_jid character varying(128) NOT NULL,
    group_name character varying(200),
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    updated_at timestamp without time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.whatsapp_group_mappings FORCE ROW LEVEL SECURITY;


--
-- Name: whatsapp_group_mappings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.whatsapp_group_mappings_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: whatsapp_group_mappings_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.whatsapp_group_mappings_id_seq OWNED BY public.whatsapp_group_mappings.id;


--
-- Name: whatsapp_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.whatsapp_messages (
    phone character varying(20) NOT NULL,
    id character varying(40) NOT NULL,
    institution_id character varying(20),
    body text NOT NULL,
    event character varying(60),
    campaign_id character varying(60),
    recipient_user_id character varying(128),
    status character varying(20) DEFAULT 'queued'::character varying NOT NULL,
    provider character varying(40),
    provider_message_id character varying(120),
    error text,
    queued_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    delivered_at timestamp with time zone,
    failed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.whatsapp_messages FORCE ROW LEVEL SECURITY;


--
-- Name: workflow_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workflow_definitions (
    id character varying(80) NOT NULL,
    module_code character varying(40) NOT NULL,
    entity character varying(60) NOT NULL,
    name character varying(120) NOT NULL,
    description text,
    initial_state character varying(40) DEFAULT 'draft'::character varying NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: workflow_instances; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workflow_instances (
    id character varying(40) NOT NULL,
    institution_id character varying(20) NOT NULL,
    workflow_code character varying(80) NOT NULL,
    entity_type character varying(60) NOT NULL,
    entity_id character varying(80) NOT NULL,
    state character varying(40) DEFAULT 'draft'::character varying NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    context jsonb DEFAULT '{}'::jsonb NOT NULL,
    history jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_by character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    state_entered_at timestamp with time zone DEFAULT now() NOT NULL,
    decided_by character varying(128),
    decided_at timestamp with time zone,
    due_at timestamp with time zone,
    closed_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.workflow_instances FORCE ROW LEVEL SECURITY;


--
-- Name: workflow_transitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workflow_transitions (
    id character varying(40) NOT NULL,
    workflow_code character varying(80) NOT NULL,
    from_state character varying(40) NOT NULL,
    action character varying(40) NOT NULL,
    to_state character varying(40) NOT NULL,
    label character varying(80) DEFAULT ''::character varying NOT NULL,
    required_capability character varying(80),
    allowed_roles jsonb,
    sla_hours integer,
    is_terminal boolean DEFAULT false NOT NULL,
    "order" integer DEFAULT 0 NOT NULL,
    requires_comment boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: admission_batches id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches ALTER COLUMN id SET DEFAULT nextval('public.admission_batches_id_seq'::regclass);


--
-- Name: attendance_audit id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_audit ALTER COLUMN id SET DEFAULT nextval('public.attendance_audit_id_seq'::regclass);


--
-- Name: attendance_decisions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_decisions ALTER COLUMN id SET DEFAULT nextval('public.attendance_decisions_id_seq'::regclass);


--
-- Name: attendance_records id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records ALTER COLUMN id SET DEFAULT nextval('public.attendance_records_id_seq'::regclass);


--
-- Name: attendance_summary id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary ALTER COLUMN id SET DEFAULT nextval('public.attendance_summary_id_seq'::regclass);


--
-- Name: audit_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ALTER COLUMN id SET DEFAULT nextval('public.audit_logs_id_seq'::regclass);


--
-- Name: authority_documents id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents ALTER COLUMN id SET DEFAULT nextval('public.authority_documents_id_seq'::regclass);


--
-- Name: board_configs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_configs ALTER COLUMN id SET DEFAULT nextval('public.board_configs_id_seq'::regclass);


--
-- Name: board_drift_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_drift_logs ALTER COLUMN id SET DEFAULT nextval('public.board_drift_logs_id_seq'::regclass);


--
-- Name: board_heartbeats id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_heartbeats ALTER COLUMN id SET DEFAULT nextval('public.board_heartbeats_id_seq'::regclass);


--
-- Name: board_profiles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles ALTER COLUMN id SET DEFAULT nextval('public.board_profiles_id_seq'::regclass);


--
-- Name: board_update_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_update_logs ALTER COLUMN id SET DEFAULT nextval('public.board_update_logs_id_seq'::regclass);


--
-- Name: bus_boardings id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_boardings ALTER COLUMN id SET DEFAULT nextval('public.bus_boardings_id_seq'::regclass);


--
-- Name: bus_devices id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_devices ALTER COLUMN id SET DEFAULT nextval('public.bus_devices_id_seq'::regclass);


--
-- Name: bus_positions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_positions ALTER COLUMN id SET DEFAULT nextval('public.bus_positions_id_seq'::regclass);


--
-- Name: bus_tap_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_tap_events ALTER COLUMN id SET DEFAULT nextval('public.bus_tap_events_id_seq'::regclass);


--
-- Name: bus_trips id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_trips ALTER COLUMN id SET DEFAULT nextval('public.bus_trips_id_seq'::regclass);


--
-- Name: calendar_actions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_actions ALTER COLUMN id SET DEFAULT nextval('public.calendar_actions_id_seq'::regclass);


--
-- Name: calendar_day_tasks id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_day_tasks ALTER COLUMN id SET DEFAULT nextval('public.calendar_day_tasks_id_seq'::regclass);


--
-- Name: calendar_days id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_days ALTER COLUMN id SET DEFAULT nextval('public.calendar_days_id_seq'::regclass);


--
-- Name: calendar_declarations id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_declarations ALTER COLUMN id SET DEFAULT nextval('public.calendar_declarations_id_seq'::regclass);


--
-- Name: database_health_snapshots id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.database_health_snapshots ALTER COLUMN id SET DEFAULT nextval('public.database_health_snapshots_id_seq'::regclass);


--
-- Name: devices id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devices ALTER COLUMN id SET DEFAULT nextval('public.devices_id_seq'::regclass);


--
-- Name: enrollments id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments ALTER COLUMN id SET DEFAULT nextval('public.enrollments_id_seq'::regclass);


--
-- Name: exam_series id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series ALTER COLUMN id SET DEFAULT nextval('public.exam_series_id_seq'::regclass);


--
-- Name: exam_sessions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions ALTER COLUMN id SET DEFAULT nextval('public.exam_sessions_id_seq'::regclass);


--
-- Name: faculty_profiles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles ALTER COLUMN id SET DEFAULT nextval('public.faculty_profiles_id_seq'::regclass);


--
-- Name: otp_verifications id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.otp_verifications ALTER COLUMN id SET DEFAULT nextval('public.otp_verifications_id_seq'::regclass);


--
-- Name: security_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.security_events ALTER COLUMN id SET DEFAULT nextval('public.security_events_id_seq'::regclass);


--
-- Name: slot_definitions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.slot_definitions ALTER COLUMN id SET DEFAULT nextval('public.slot_definitions_id_seq'::regclass);


--
-- Name: student_profiles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles ALTER COLUMN id SET DEFAULT nextval('public.student_profiles_id_seq'::regclass);


--
-- Name: timetable_overrides id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides ALTER COLUMN id SET DEFAULT nextval('public.timetable_overrides_id_seq'::regclass);


--
-- Name: timetable_slots id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots ALTER COLUMN id SET DEFAULT nextval('public.timetable_slots_id_seq'::regclass);


--
-- Name: used_nonces id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.used_nonces ALTER COLUMN id SET DEFAULT nextval('public.used_nonces_id_seq'::regclass);


--
-- Name: whatsapp_group_mappings id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.whatsapp_group_mappings ALTER COLUMN id SET DEFAULT nextval('public.whatsapp_group_mappings_id_seq'::regclass);


--
-- Name: daily_attendance daily_attendance_pkey; Type: CONSTRAINT; Schema: analytics; Owner: -
--

ALTER TABLE ONLY analytics.daily_attendance
    ADD CONSTRAINT daily_attendance_pkey PRIMARY KEY (attendance_date, course_code, section_id);


--
-- Name: faculty_summary faculty_summary_pkey; Type: CONSTRAINT; Schema: analytics; Owner: -
--

ALTER TABLE ONLY analytics.faculty_summary
    ADD CONSTRAINT faculty_summary_pkey PRIMARY KEY (academic_year, semester, faculty_id, course_code);


--
-- Name: academic_terms academic_terms_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.academic_terms
    ADD CONSTRAINT academic_terms_pkey PRIMARY KEY (id);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: artifact_usage artifact_usage_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifact_usage
    ADD CONSTRAINT artifact_usage_pkey PRIMARY KEY (institution_id, user_id, kind);


--
-- Name: artifacts artifacts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_pkey PRIMARY KEY (id);


--
-- Name: artifacts artifacts_storage_path_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_storage_path_key UNIQUE (storage_path);


--
-- Name: attendance_audit attendance_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_audit
    ADD CONSTRAINT attendance_audit_pkey PRIMARY KEY (id);


--
-- Name: attendance_records attendance_records_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records
    ADD CONSTRAINT attendance_records_pkey PRIMARY KEY (id);


--
-- Name: attendance_sessions attendance_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_pkey PRIMARY KEY (id);


--
-- Name: attendance_summary attendance_summary_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT attendance_summary_pkey PRIMARY KEY (id);


--
-- Name: audit_logs audit_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_pkey PRIMARY KEY (id);


--
-- Name: board_commands board_commands_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_commands
    ADD CONSTRAINT board_commands_pkey PRIMARY KEY (id);


--
-- Name: configs configs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.configs
    ADD CONSTRAINT configs_pkey PRIMARY KEY (config_key);


--
-- Name: courses courses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_pkey PRIMARY KEY (code);


--
-- Name: database_health_snapshots database_health_snapshots_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.database_health_snapshots
    ADD CONSTRAINT database_health_snapshots_pkey PRIMARY KEY (id);


--
-- Name: departments departments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.departments
    ADD CONSTRAINT departments_pkey PRIMARY KEY (id);


--
-- Name: device_tokens device_tokens_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_tokens
    ADD CONSTRAINT device_tokens_pkey PRIMARY KEY (id);


--
-- Name: devices devices_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devices
    ADD CONSTRAINT devices_pkey PRIMARY KEY (id);


--
-- Name: enrollment_import_queue enrollment_import_queue_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollment_import_queue
    ADD CONSTRAINT enrollment_import_queue_pkey PRIMARY KEY (id);


--
-- Name: enrollments enrollments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_pkey PRIMARY KEY (id);


--
-- Name: faculty_profiles faculty_profiles_employee_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT faculty_profiles_employee_id_key UNIQUE (employee_id);


--
-- Name: faculty_profiles faculty_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT faculty_profiles_pkey PRIMARY KEY (id);


--
-- Name: faculty_profiles faculty_profiles_user_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT faculty_profiles_user_id_key UNIQUE (user_id);


--
-- Name: feature_flags feature_flags_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.feature_flags
    ADD CONSTRAINT feature_flags_pkey PRIMARY KEY (key);


--
-- Name: firmware_releases firmware_releases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.firmware_releases
    ADD CONSTRAINT firmware_releases_pkey PRIMARY KEY (id);


--
-- Name: firmware_releases firmware_releases_version_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.firmware_releases
    ADD CONSTRAINT firmware_releases_version_key UNIQUE (version);


--
-- Name: idempotency_keys idempotency_keys_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.idempotency_keys
    ADD CONSTRAINT idempotency_keys_pkey PRIMARY KEY (institution_id, key, endpoint);


--
-- Name: institution_domains institution_domains_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_domains
    ADD CONSTRAINT institution_domains_pkey PRIMARY KEY (id);


--
-- Name: institution_function_overrides institution_function_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_function_overrides
    ADD CONSTRAINT institution_function_overrides_pkey PRIMARY KEY (id);


--
-- Name: institution_persona_presence institution_persona_presence_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_persona_presence
    ADD CONSTRAINT institution_persona_presence_pkey PRIMARY KEY (institution_id, persona);


--
-- Name: institutions institutions_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institutions
    ADD CONSTRAINT institutions_code_key UNIQUE (code);


--
-- Name: institutions institutions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institutions
    ADD CONSTRAINT institutions_pkey PRIMARY KEY (id);


--
-- Name: keystore_keys keystore_keys_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.keystore_keys
    ADD CONSTRAINT keystore_keys_pkey PRIMARY KEY (key_id);


--
-- Name: media_push_sessions media_push_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.media_push_sessions
    ADD CONSTRAINT media_push_sessions_pkey PRIMARY KEY (id);


--
-- Name: module_seats module_seats_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.module_seats
    ADD CONSTRAINT module_seats_pkey PRIMARY KEY (institution_id, user_id, module_code);


--
-- Name: notification_audience_members notification_audience_members_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_audience_members
    ADD CONSTRAINT notification_audience_members_pkey PRIMARY KEY (id);


--
-- Name: notification_audience notification_audience_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_audience
    ADD CONSTRAINT notification_audience_pkey PRIMARY KEY (notification_id);


--
-- Name: notification_deliveries notification_deliveries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_pkey PRIMARY KEY (id);


--
-- Name: notification_metrics notification_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_metrics
    ADD CONSTRAINT notification_metrics_pkey PRIMARY KEY (notification_id);


--
-- Name: notification_preferences notification_preferences_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_preferences
    ADD CONSTRAINT notification_preferences_pkey PRIMARY KEY (id);


--
-- Name: notifications notifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_pkey PRIMARY KEY (id);


--
-- Name: scope_assignments org_assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_assignments
    ADD CONSTRAINT org_assignments_pkey PRIMARY KEY (id);


--
-- Name: scope_nodes org_units_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_nodes
    ADD CONSTRAINT org_units_pkey PRIMARY KEY (id);


--
-- Name: otp_verifications otp_verifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.otp_verifications
    ADD CONSTRAINT otp_verifications_pkey PRIMARY KEY (id);


--
-- Name: period_grids period_grids_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.period_grids
    ADD CONSTRAINT period_grids_pkey PRIMARY KEY (id);


--
-- Name: periods periods_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.periods
    ADD CONSTRAINT periods_pkey PRIMARY KEY (id);


--
-- Name: admission_batches pk_admission_batches; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches
    ADD CONSTRAINT pk_admission_batches PRIMARY KEY (id);


--
-- Name: admission_contacts pk_admission_contacts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_contacts
    ADD CONSTRAINT pk_admission_contacts PRIMARY KEY (id);


--
-- Name: admissions pk_admissions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT pk_admissions PRIMARY KEY (id);


--
-- Name: alumni_records pk_alumni_records; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alumni_records
    ADD CONSTRAINT pk_alumni_records PRIMARY KEY (id);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: attendance_decisions pk_attendance_decisions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_decisions
    ADD CONSTRAINT pk_attendance_decisions PRIMARY KEY (id);


--
-- Name: authority_documents pk_authority_documents; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT pk_authority_documents PRIMARY KEY (id);


--
-- Name: board_configs pk_board_configs; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_configs
    ADD CONSTRAINT pk_board_configs PRIMARY KEY (id);


--
-- Name: board_drift_logs pk_board_drift_logs; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_drift_logs
    ADD CONSTRAINT pk_board_drift_logs PRIMARY KEY (id);


--
-- Name: board_heartbeats pk_board_heartbeats; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_heartbeats
    ADD CONSTRAINT pk_board_heartbeats PRIMARY KEY (id);


--
-- Name: board_profiles pk_board_profiles; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT pk_board_profiles PRIMARY KEY (id);


--
-- Name: board_update_logs pk_board_update_logs; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_update_logs
    ADD CONSTRAINT pk_board_update_logs PRIMARY KEY (id);


--
-- Name: bus_boardings pk_bus_boardings; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_boardings
    ADD CONSTRAINT pk_bus_boardings PRIMARY KEY (id);


--
-- Name: bus_devices pk_bus_devices; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_devices
    ADD CONSTRAINT pk_bus_devices PRIMARY KEY (id);


--
-- Name: bus_positions pk_bus_positions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_positions
    ADD CONSTRAINT pk_bus_positions PRIMARY KEY (id);


--
-- Name: bus_tap_events pk_bus_tap_events; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_tap_events
    ADD CONSTRAINT pk_bus_tap_events PRIMARY KEY (id);


--
-- Name: bus_trips pk_bus_trips; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_trips
    ADD CONSTRAINT pk_bus_trips PRIMARY KEY (id);


--
-- Name: calendar_actions pk_calendar_actions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_actions
    ADD CONSTRAINT pk_calendar_actions PRIMARY KEY (id);


--
-- Name: calendar_day_tasks pk_calendar_day_tasks; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_day_tasks
    ADD CONSTRAINT pk_calendar_day_tasks PRIMARY KEY (id);


--
-- Name: calendar_days pk_calendar_days; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_days
    ADD CONSTRAINT pk_calendar_days PRIMARY KEY (id);


--
-- Name: calendar_declarations pk_calendar_declarations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_declarations
    ADD CONSTRAINT pk_calendar_declarations PRIMARY KEY (id);


--
-- Name: calendar_sources pk_calendar_sources; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_sources
    ADD CONSTRAINT pk_calendar_sources PRIMARY KEY (id);


--
-- Name: campuses pk_campuses; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.campuses
    ADD CONSTRAINT pk_campuses PRIMARY KEY (id);


--
-- Name: checklist_instances pk_checklist_instances; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_instances
    ADD CONSTRAINT pk_checklist_instances PRIMARY KEY (id);


--
-- Name: checklist_items pk_checklist_items; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_items
    ADD CONSTRAINT pk_checklist_items PRIMARY KEY (id);


--
-- Name: checklist_templates pk_checklist_templates; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_templates
    ADD CONSTRAINT pk_checklist_templates PRIMARY KEY (id);


--
-- Name: course_outcomes pk_course_outcomes; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_outcomes
    ADD CONSTRAINT pk_course_outcomes PRIMARY KEY (id);


--
-- Name: discipline_categories pk_discipline_categories; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_categories
    ADD CONSTRAINT pk_discipline_categories PRIMARY KEY (id);


--
-- Name: discipline_records pk_discipline_records; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_records
    ADD CONSTRAINT pk_discipline_records PRIMARY KEY (id);


--
-- Name: discipline_types pk_discipline_types; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_types
    ADD CONSTRAINT pk_discipline_types PRIMARY KEY (id);


--
-- Name: dnd_registry pk_dnd_registry; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.dnd_registry
    ADD CONSTRAINT pk_dnd_registry PRIMARY KEY (id);


--
-- Name: document_series pk_document_series; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_series
    ADD CONSTRAINT pk_document_series PRIMARY KEY (id);


--
-- Name: domain_events pk_domain_events; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.domain_events
    ADD CONSTRAINT pk_domain_events PRIMARY KEY (id);


--
-- Name: email_messages pk_email_messages; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_messages
    ADD CONSTRAINT pk_email_messages PRIMARY KEY (id);


--
-- Name: exam_cycles pk_exam_cycles; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT pk_exam_cycles PRIMARY KEY (id);


--
-- Name: exam_marks pk_exam_marks; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT pk_exam_marks PRIMARY KEY (id);


--
-- Name: exam_registrations pk_exam_registrations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_registrations
    ADD CONSTRAINT pk_exam_registrations PRIMARY KEY (id);


--
-- Name: exam_seating pk_exam_seating; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT pk_exam_seating PRIMARY KEY (id);


--
-- Name: exam_series pk_exam_series; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT pk_exam_series PRIMARY KEY (id);


--
-- Name: exam_sessions pk_exam_sessions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT pk_exam_sessions PRIMARY KEY (id);


--
-- Name: exam_subjects pk_exam_subjects; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_subjects
    ADD CONSTRAINT pk_exam_subjects PRIMARY KEY (id);


--
-- Name: exam_types pk_exam_types; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_types
    ADD CONSTRAINT pk_exam_types PRIMARY KEY (id);


--
-- Name: exit_clearances pk_exit_clearances; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_clearances
    ADD CONSTRAINT pk_exit_clearances PRIMARY KEY (id);


--
-- Name: exit_documents pk_exit_documents; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_documents
    ADD CONSTRAINT pk_exit_documents PRIMARY KEY (id);


--
-- Name: exit_requests pk_exit_requests; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_requests
    ADD CONSTRAINT pk_exit_requests PRIMARY KEY (id);


--
-- Name: faculty_allocations pk_faculty_allocations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT pk_faculty_allocations PRIMARY KEY (id);


--
-- Name: faculty_period_alerts pk_faculty_period_alerts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_period_alerts
    ADD CONSTRAINT pk_faculty_period_alerts PRIMARY KEY (id);


--
-- Name: faculty_pins pk_faculty_pins; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_pins
    ADD CONSTRAINT pk_faculty_pins PRIMARY KEY (faculty_id);


--
-- Name: fee_adjustments pk_fee_adjustments; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_adjustments
    ADD CONSTRAINT pk_fee_adjustments PRIMARY KEY (id);


--
-- Name: fee_agreement_lines pk_fee_agreement_lines; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreement_lines
    ADD CONSTRAINT pk_fee_agreement_lines PRIMARY KEY (id);


--
-- Name: fee_agreements pk_fee_agreements; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreements
    ADD CONSTRAINT pk_fee_agreements PRIMARY KEY (id);


--
-- Name: fee_firms pk_fee_firms; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_firms
    ADD CONSTRAINT pk_fee_firms PRIMARY KEY (id);


--
-- Name: fee_heads pk_fee_heads; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_heads
    ADD CONSTRAINT pk_fee_heads PRIMARY KEY (id);


--
-- Name: fee_instalments pk_fee_instalments; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_instalments
    ADD CONSTRAINT pk_fee_instalments PRIMARY KEY (id);


--
-- Name: fee_receipts pk_fee_receipts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT pk_fee_receipts PRIMARY KEY (id);


--
-- Name: fee_refunds pk_fee_refunds; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT pk_fee_refunds PRIMARY KEY (id);


--
-- Name: fee_structure_lines pk_fee_structure_lines; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structure_lines
    ADD CONSTRAINT pk_fee_structure_lines PRIMARY KEY (id);


--
-- Name: fee_structures pk_fee_structures; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structures
    ADD CONSTRAINT pk_fee_structures PRIMARY KEY (id);


--
-- Name: grade_bands pk_grade_bands; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_bands
    ADD CONSTRAINT pk_grade_bands PRIMARY KEY (id);


--
-- Name: grade_scales pk_grade_scales; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_scales
    ADD CONSTRAINT pk_grade_scales PRIMARY KEY (id);


--
-- Name: institution_clients pk_institution_clients; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_clients
    ADD CONSTRAINT pk_institution_clients PRIMARY KEY (institution_id, client_code);


--
-- Name: institution_modules pk_institution_modules; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_modules
    ADD CONSTRAINT pk_institution_modules PRIMARY KEY (institution_id, module_code);


--
-- Name: institution_role_permissions pk_institution_role_permissions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_role_permissions
    ADD CONSTRAINT pk_institution_role_permissions PRIMARY KEY (institution_id, role_key, permission);


--
-- Name: institution_roles pk_institution_roles; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_roles
    ADD CONSTRAINT pk_institution_roles PRIMARY KEY (institution_id, role_key);


--
-- Name: institution_settings pk_institution_settings; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_settings
    ADD CONSTRAINT pk_institution_settings PRIMARY KEY (id);


--
-- Name: institution_user_group_members pk_institution_user_group_members; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_members
    ADD CONSTRAINT pk_institution_user_group_members PRIMARY KEY (id);


--
-- Name: institution_user_group_roles pk_institution_user_group_roles; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_roles
    ADD CONSTRAINT pk_institution_user_group_roles PRIMARY KEY (id);


--
-- Name: institution_user_groups pk_institution_user_groups; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_groups
    ADD CONSTRAINT pk_institution_user_groups PRIMARY KEY (id);


--
-- Name: lab_experiments pk_lab_experiments; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_experiments
    ADD CONSTRAINT pk_lab_experiments PRIMARY KEY (id);


--
-- Name: leave_requests pk_leave_requests; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.leave_requests
    ADD CONSTRAINT pk_leave_requests PRIMARY KEY (id);


--
-- Name: notification_channels pk_notification_channels; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_channels
    ADD CONSTRAINT pk_notification_channels PRIMARY KEY (id);


--
-- Name: platform_admins pk_platform_admins; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.platform_admins
    ADD CONSTRAINT pk_platform_admins PRIMARY KEY (id);


--
-- Name: platform_audit_events pk_platform_audit_events; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.platform_audit_events
    ADD CONSTRAINT pk_platform_audit_events PRIMARY KEY (id);


--
-- Name: regulations pk_regulations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.regulations
    ADD CONSTRAINT pk_regulations PRIMARY KEY (id);


--
-- Name: report_column_defs pk_report_column_defs; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_column_defs
    ADD CONSTRAINT pk_report_column_defs PRIMARY KEY (id);


--
-- Name: report_definitions pk_report_definitions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_definitions
    ADD CONSTRAINT pk_report_definitions PRIMARY KEY (id);


--
-- Name: report_saved_views pk_report_saved_views; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_saved_views
    ADD CONSTRAINT pk_report_saved_views PRIMARY KEY (id);


--
-- Name: report_templates pk_report_templates; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_templates
    ADD CONSTRAINT pk_report_templates PRIMARY KEY (id);


--
-- Name: resources pk_resources; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.resources
    ADD CONSTRAINT pk_resources PRIMARY KEY (id);


--
-- Name: role_capabilities pk_role_capabilities; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_capabilities
    ADD CONSTRAINT pk_role_capabilities PRIMARY KEY (institution_id, persona, capability);


--
-- Name: role_capability_overrides pk_role_capability_overrides; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_capability_overrides
    ADD CONSTRAINT pk_role_capability_overrides PRIMARY KEY (institution_id, role_key, capability);


--
-- Name: session_attendees pk_session_attendees; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.session_attendees
    ADD CONSTRAINT pk_session_attendees PRIMARY KEY (id);


--
-- Name: sms_messages pk_sms_messages; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sms_messages
    ADD CONSTRAINT pk_sms_messages PRIMARY KEY (id);


--
-- Name: student_additional_info pk_student_additional_info; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_additional_info
    ADD CONSTRAINT pk_student_additional_info PRIMARY KEY (id);


--
-- Name: student_addresses pk_student_addresses; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_addresses
    ADD CONSTRAINT pk_student_addresses PRIMARY KEY (id);


--
-- Name: student_documents pk_student_documents; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_documents
    ADD CONSTRAINT pk_student_documents PRIMARY KEY (id);


--
-- Name: student_family_photos pk_student_family_photos; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_family_photos
    ADD CONSTRAINT pk_student_family_photos PRIMARY KEY (id);


--
-- Name: student_guardians pk_student_guardians; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_guardians
    ADD CONSTRAINT pk_student_guardians PRIMARY KEY (id);


--
-- Name: student_illness_records pk_student_illness_records; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_illness_records
    ADD CONSTRAINT pk_student_illness_records PRIMARY KEY (id);


--
-- Name: student_medical_notes pk_student_medical_notes; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_notes
    ADD CONSTRAINT pk_student_medical_notes PRIMARY KEY (id);


--
-- Name: student_medical_observations pk_student_medical_observations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_observations
    ADD CONSTRAINT pk_student_medical_observations PRIMARY KEY (id);


--
-- Name: student_notes pk_student_notes; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_notes
    ADD CONSTRAINT pk_student_notes PRIMARY KEY (id);


--
-- Name: student_office_flags pk_student_office_flags; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_flags
    ADD CONSTRAINT pk_student_office_flags PRIMARY KEY (id);


--
-- Name: student_office_use pk_student_office_use; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_use
    ADD CONSTRAINT pk_student_office_use PRIMARY KEY (id);


--
-- Name: student_promotions pk_student_promotions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT pk_student_promotions PRIMARY KEY (id);


--
-- Name: student_siblings pk_student_siblings; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_siblings
    ADD CONSTRAINT pk_student_siblings PRIMARY KEY (id);


--
-- Name: student_topic_bookmarks pk_student_topic_bookmarks; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_topic_bookmarks
    ADD CONSTRAINT pk_student_topic_bookmarks PRIMARY KEY (id);


--
-- Name: student_transfers pk_student_transfers; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT pk_student_transfers PRIMARY KEY (id);


--
-- Name: student_withdrawals pk_student_withdrawals; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_withdrawals
    ADD CONSTRAINT pk_student_withdrawals PRIMARY KEY (id);


--
-- Name: subject_syllabi pk_subject_syllabi; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_syllabi
    ADD CONSTRAINT pk_subject_syllabi PRIMARY KEY (id);


--
-- Name: subject_textbooks pk_subject_textbooks; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_textbooks
    ADD CONSTRAINT pk_subject_textbooks PRIMARY KEY (id);


--
-- Name: syllabus_topics pk_syllabus_topics; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_topics
    ADD CONSTRAINT pk_syllabus_topics PRIMARY KEY (id);


--
-- Name: syllabus_units pk_syllabus_units; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_units
    ADD CONSTRAINT pk_syllabus_units PRIMARY KEY (id);


--
-- Name: tenant_api_tokens pk_tenant_api_tokens; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_api_tokens
    ADD CONSTRAINT pk_tenant_api_tokens PRIMARY KEY (id);


--
-- Name: tenant_audit_events pk_tenant_audit_events; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_audit_events
    ADD CONSTRAINT pk_tenant_audit_events PRIMARY KEY (id);


--
-- Name: tenant_handovers pk_tenant_handovers; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_handovers
    ADD CONSTRAINT pk_tenant_handovers PRIMARY KEY (id);


--
-- Name: tenant_onboarding_records pk_tenant_onboarding_records; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_onboarding_records
    ADD CONSTRAINT pk_tenant_onboarding_records PRIMARY KEY (id);


--
-- Name: tenant_setup_drafts pk_tenant_setup_drafts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_setup_drafts
    ADD CONSTRAINT pk_tenant_setup_drafts PRIMARY KEY (id);


--
-- Name: timetable_overrides pk_timetable_overrides; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides
    ADD CONSTRAINT pk_timetable_overrides PRIMARY KEY (id);


--
-- Name: timetable_versions pk_timetable_versions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT pk_timetable_versions PRIMARY KEY (id);


--
-- Name: topic_completions pk_topic_completions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT pk_topic_completions PRIMARY KEY (id);


--
-- Name: user_campuses pk_user_campuses; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_campuses
    ADD CONSTRAINT pk_user_campuses PRIMARY KEY (id);


--
-- Name: user_capability_overrides pk_user_capability_overrides; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_capability_overrides
    ADD CONSTRAINT pk_user_capability_overrides PRIMARY KEY (user_id, institution_id, permission);


--
-- Name: user_roles pk_user_roles; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT pk_user_roles PRIMARY KEY (id);


--
-- Name: webhook_deliveries pk_webhook_deliveries; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT pk_webhook_deliveries PRIMARY KEY (id);


--
-- Name: webhook_endpoints pk_webhook_endpoints; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.webhook_endpoints
    ADD CONSTRAINT pk_webhook_endpoints PRIMARY KEY (id);


--
-- Name: whatsapp_group_mappings pk_whatsapp_group_mappings; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.whatsapp_group_mappings
    ADD CONSTRAINT pk_whatsapp_group_mappings PRIMARY KEY (id);


--
-- Name: whatsapp_messages pk_whatsapp_messages; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.whatsapp_messages
    ADD CONSTRAINT pk_whatsapp_messages PRIMARY KEY (id);


--
-- Name: workflow_definitions pk_workflow_definitions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_definitions
    ADD CONSTRAINT pk_workflow_definitions PRIMARY KEY (id);


--
-- Name: workflow_instances pk_workflow_instances; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_instances
    ADD CONSTRAINT pk_workflow_instances PRIMARY KEY (id);


--
-- Name: workflow_transitions pk_workflow_transitions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_transitions
    ADD CONSTRAINT pk_workflow_transitions PRIMARY KEY (id);


--
-- Name: plan_definitions plan_definitions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.plan_definitions
    ADD CONSTRAINT plan_definitions_pkey PRIMARY KEY (code);


--
-- Name: programs programs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.programs
    ADD CONSTRAINT programs_pkey PRIMARY KEY (id);


--
-- Name: role_bundles role_bundles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_bundles
    ADD CONSTRAINT role_bundles_pkey PRIMARY KEY (id);


--
-- Name: room_spaces room_spaces_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.room_spaces
    ADD CONSTRAINT room_spaces_pkey PRIMARY KEY (id);


--
-- Name: rooms rooms_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rooms
    ADD CONSTRAINT rooms_pkey PRIMARY KEY (id);


--
-- Name: sections sections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sections
    ADD CONSTRAINT sections_pkey PRIMARY KEY (id);


--
-- Name: security_events security_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.security_events
    ADD CONSTRAINT security_events_pkey PRIMARY KEY (id);


--
-- Name: slot_definitions slot_definitions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.slot_definitions
    ADD CONSTRAINT slot_definitions_pkey PRIMARY KEY (id);


--
-- Name: stored_notifications stored_notifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stored_notifications
    ADD CONSTRAINT stored_notifications_pkey PRIMARY KEY (id);


--
-- Name: student_profiles student_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT student_profiles_pkey PRIMARY KEY (id);


--
-- Name: time_patterns time_patterns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.time_patterns
    ADD CONSTRAINT time_patterns_pkey PRIMARY KEY (id);


--
-- Name: timetable_slots timetable_slots_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_pkey PRIMARY KEY (id);


--
-- Name: token_blacklist token_blacklist_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.token_blacklist
    ADD CONSTRAINT token_blacklist_pkey PRIMARY KEY (token_id);


--
-- Name: academic_terms uq_academic_terms_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.academic_terms
    ADD CONSTRAINT uq_academic_terms_code UNIQUE (institution_id, code);


--
-- Name: academic_terms uq_academic_terms_inst_year_sem; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.academic_terms
    ADD CONSTRAINT uq_academic_terms_inst_year_sem UNIQUE (institution_id, academic_year, semester);


--
-- Name: admission_batches uq_admission_batches_code_program; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches
    ADD CONSTRAINT uq_admission_batches_code_program UNIQUE (institution_id, code, program_id);


--
-- Name: authority_documents uq_authority_documents_source_hash; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT uq_authority_documents_source_hash UNIQUE (institution_id, file_hash);


--
-- Name: authority_documents uq_authority_documents_title_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT uq_authority_documents_title_version UNIQUE (institution_id, document_type, title, version_no);


--
-- Name: board_profiles uq_board_profiles_user_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT uq_board_profiles_user_id UNIQUE (user_id);


--
-- Name: bus_boardings uq_boardings_trip_card; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_boardings
    ADD CONSTRAINT uq_boardings_trip_card UNIQUE (trip_id, card_uid);


--
-- Name: campuses uq_campuses_tenant_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.campuses
    ADD CONSTRAINT uq_campuses_tenant_code UNIQUE (institution_id, code);


--
-- Name: campuses uq_campuses_tenant_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.campuses
    ADD CONSTRAINT uq_campuses_tenant_id UNIQUE (institution_id, id);


--
-- Name: course_outcomes uq_course_outcome_course_reg_co; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_outcomes
    ADD CONSTRAINT uq_course_outcome_course_reg_co UNIQUE (course_code, regulation_id, co_number);


--
-- Name: document_series uq_document_series_scope; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_series
    ADD CONSTRAINT uq_document_series_scope UNIQUE (institution_id, series_key, scope_chain, fiscal_key);


--
-- Name: enrollments uq_enrollment_per_period; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT uq_enrollment_per_period UNIQUE (student_id, course_code, section_id, academic_year, semester);


--
-- Name: exam_marks uq_exam_marks_registration_subject; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT uq_exam_marks_registration_subject UNIQUE (registration_id, exam_subject_id);


--
-- Name: exam_registrations uq_exam_registrations_cycle_student; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_registrations
    ADD CONSTRAINT uq_exam_registrations_cycle_student UNIQUE (exam_cycle_id, student_id);


--
-- Name: exam_seating uq_exam_seating_registration; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT uq_exam_seating_registration UNIQUE (registration_id);


--
-- Name: exam_seating uq_exam_seating_room_seat; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT uq_exam_seating_room_seat UNIQUE (exam_cycle_id, room_id, seat_number);


--
-- Name: exam_series uq_exam_series_code_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT uq_exam_series_code_version UNIQUE (institution_id, code, version_no);


--
-- Name: exam_subjects uq_exam_subjects_cycle_subject; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_subjects
    ADD CONSTRAINT uq_exam_subjects_cycle_subject UNIQUE (exam_cycle_id, subject_code);


--
-- Name: faculty_allocations uq_faculty_allocations; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT uq_faculty_allocations UNIQUE (faculty_id, course_code, section_id, academic_year, semester);


--
-- Name: fee_instalments uq_fee_instalments; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_instalments
    ADD CONSTRAINT uq_fee_instalments UNIQUE (agreement_id, head_id, sequence);


--
-- Name: fee_receipts uq_fee_receipts_institution_number; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT uq_fee_receipts_institution_number UNIQUE (institution_id, number);


--
-- Name: grade_bands uq_grade_bands_scale_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_bands
    ADD CONSTRAINT uq_grade_bands_scale_code UNIQUE (grade_scale_id, code);


--
-- Name: institution_user_groups uq_group_institution_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_groups
    ADD CONSTRAINT uq_group_institution_key UNIQUE (institution_id, group_key);


--
-- Name: institution_user_group_members uq_group_member; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_members
    ADD CONSTRAINT uq_group_member UNIQUE (group_id, user_id);


--
-- Name: institution_user_group_roles uq_group_role; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_roles
    ADD CONSTRAINT uq_group_role UNIQUE (group_id, role_key, scope_type, scope_id);


--
-- Name: institution_domains uq_institution_domains_domain; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_domains
    ADD CONSTRAINT uq_institution_domains_domain UNIQUE (domain);


--
-- Name: period_grids uq_period_grids_inst_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.period_grids
    ADD CONSTRAINT uq_period_grids_inst_code UNIQUE (institution_id, code);


--
-- Name: periods uq_periods_grid_number; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.periods
    ADD CONSTRAINT uq_periods_grid_number UNIQUE (grid_id, period_number);


--
-- Name: periods uq_periods_grid_time; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.periods
    ADD CONSTRAINT uq_periods_grid_time UNIQUE (grid_id, start_time, end_time);


--
-- Name: platform_admins uq_platform_admins_email; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.platform_admins
    ADD CONSTRAINT uq_platform_admins_email UNIQUE (email);


--
-- Name: platform_admins uq_platform_admins_firebase_uid; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.platform_admins
    ADD CONSTRAINT uq_platform_admins_firebase_uid UNIQUE (firebase_uid);


--
-- Name: notification_preferences uq_preferences_user_channel; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_preferences
    ADD CONSTRAINT uq_preferences_user_channel UNIQUE (user_id, channel);


--
-- Name: regulations uq_regulations_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.regulations
    ADD CONSTRAINT uq_regulations_code UNIQUE (code);


--
-- Name: report_definitions uq_report_definitions_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_definitions
    ADD CONSTRAINT uq_report_definitions_code UNIQUE (code);


--
-- Name: session_attendees uq_session_attendee; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.session_attendees
    ADD CONSTRAINT uq_session_attendee UNIQUE (session_id, student_id);


--
-- Name: slot_definitions uq_slot_definitions_inst_period; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.slot_definitions
    ADD CONSTRAINT uq_slot_definitions_inst_period UNIQUE (institution_id, period_number);


--
-- Name: slot_definitions uq_slot_definitions_inst_time; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.slot_definitions
    ADD CONSTRAINT uq_slot_definitions_inst_time UNIQUE (institution_id, start_time, end_time);


--
-- Name: student_additional_info uq_student_additional_info_admission_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_additional_info
    ADD CONSTRAINT uq_student_additional_info_admission_id UNIQUE (admission_id);


--
-- Name: attendance_records uq_student_session; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records
    ADD CONSTRAINT uq_student_session UNIQUE (session_id, student_id);


--
-- Name: student_topic_bookmarks uq_student_topic_bookmark; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_topic_bookmarks
    ADD CONSTRAINT uq_student_topic_bookmark UNIQUE (student_id, topic_id);


--
-- Name: subject_syllabi uq_subject_syllabus_course_reg; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_syllabi
    ADD CONSTRAINT uq_subject_syllabus_course_reg UNIQUE (course_code, regulation_id);


--
-- Name: attendance_summary uq_summary_per_enrollment; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT uq_summary_per_enrollment UNIQUE (student_id, course_code, section_id, academic_year, semester);


--
-- Name: syllabus_topics uq_syllabus_topic_unit_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_topics
    ADD CONSTRAINT uq_syllabus_topic_unit_position UNIQUE (syllabus_unit_id, "position");


--
-- Name: syllabus_units uq_syllabus_unit_course_reg_unit; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_units
    ADD CONSTRAINT uq_syllabus_unit_course_reg_unit UNIQUE (course_code, regulation_id, unit_number);


--
-- Name: tenant_api_tokens uq_tenant_api_tokens_token_hash; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_api_tokens
    ADD CONSTRAINT uq_tenant_api_tokens_token_hash UNIQUE (token_hash);


--
-- Name: tenant_handovers uq_tenant_handover_institution; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_handovers
    ADD CONSTRAINT uq_tenant_handover_institution UNIQUE (institution_id);


--
-- Name: tenant_onboarding_records uq_tenant_onboarding_record_institution_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_onboarding_records
    ADD CONSTRAINT uq_tenant_onboarding_record_institution_version UNIQUE (institution_id, version);


--
-- Name: time_patterns uq_time_patterns_inst_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.time_patterns
    ADD CONSTRAINT uq_time_patterns_inst_code UNIQUE (institution_id, code);


--
-- Name: timetable_versions uq_timetable_versions_section_term_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT uq_timetable_versions_section_term_version UNIQUE (section_id, term_id, version_no);


--
-- Name: topic_completions uq_topic_completion_topic_faculty_section; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT uq_topic_completion_topic_faculty_section UNIQUE (topic_id, faculty_id, section_id);


--
-- Name: user_campuses uq_user_campuses_user_campus; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_campuses
    ADD CONSTRAINT uq_user_campuses_user_campus UNIQUE (user_id, campus_id);


--
-- Name: workflow_transitions uq_workflow_transition_action; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_transitions
    ADD CONSTRAINT uq_workflow_transition_action UNIQUE (workflow_code, from_state, action);


--
-- Name: used_nonces used_nonces_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.used_nonces
    ADD CONSTRAINT used_nonces_pkey PRIMARY KEY (id);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: idx_audit_logs_timestamp; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_timestamp ON public.audit_logs USING btree ("timestamp");


--
-- Name: idx_notification_deliveries_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_notification_deliveries_created_at ON public.notification_deliveries USING btree (created_at);


--
-- Name: idx_stored_notifications_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_stored_notifications_created_at ON public.stored_notifications USING btree (created_at);


--
-- Name: idx_users_firebase_uid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX idx_users_firebase_uid ON public.users USING btree (firebase_uid) WHERE (firebase_uid IS NOT NULL);


--
-- Name: ix_academic_terms_inst_dates; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_academic_terms_inst_dates ON public.academic_terms USING btree (institution_id, starts_on, ends_on);


--
-- Name: ix_academic_terms_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_academic_terms_institution_id ON public.academic_terms USING btree (institution_id);


--
-- Name: ix_admission_batches_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admission_batches_institution_id ON public.admission_batches USING btree (institution_id);


--
-- Name: ix_admission_batches_program; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admission_batches_program ON public.admission_batches USING btree (institution_id, program_id);


--
-- Name: ix_admission_batches_tenant_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admission_batches_tenant_year ON public.admission_batches USING btree (institution_id, admission_year);


--
-- Name: ix_admission_contacts_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admission_contacts_admission ON public.admission_contacts USING btree (admission_id);


--
-- Name: ix_admission_contacts_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admission_contacts_institution_id ON public.admission_contacts USING btree (institution_id);


--
-- Name: ix_admissions_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_academic_year ON public.admissions USING btree (academic_year);


--
-- Name: ix_admissions_admission_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_admission_date ON public.admissions USING btree (admission_date);


--
-- Name: ix_admissions_admission_no; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_admission_no ON public.admissions USING btree (admission_no);


--
-- Name: ix_admissions_application_no; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_application_no ON public.admissions USING btree (application_no);


--
-- Name: ix_admissions_batch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_batch_id ON public.admissions USING btree (batch_id);


--
-- Name: ix_admissions_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_campus_id ON public.admissions USING btree (campus_id);


--
-- Name: ix_admissions_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_category ON public.admissions USING btree (category);


--
-- Name: ix_admissions_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_created_at ON public.admissions USING btree (created_at);


--
-- Name: ix_admissions_fee_structure_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_fee_structure_id ON public.admissions USING btree (fee_structure_id);


--
-- Name: ix_admissions_guardian_phone; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_guardian_phone ON public.admissions USING btree (guardian_phone);


--
-- Name: ix_admissions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_institution_id ON public.admissions USING btree (institution_id);


--
-- Name: ix_admissions_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_programme_id ON public.admissions USING btree (programme_id);


--
-- Name: ix_admissions_roll_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_roll_number ON public.admissions USING btree (roll_number);


--
-- Name: ix_admissions_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_section_id ON public.admissions USING btree (section_id);


--
-- Name: ix_admissions_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_source ON public.admissions USING btree (source);


--
-- Name: ix_admissions_state; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_state ON public.admissions USING btree (state);


--
-- Name: ix_admissions_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_student_id ON public.admissions USING btree (student_id);


--
-- Name: ix_admissions_student_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_student_name ON public.admissions USING btree (student_name);


--
-- Name: ix_admissions_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_workflow_code ON public.admissions USING btree (workflow_code);


--
-- Name: ix_admissions_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admissions_workflow_instance_id ON public.admissions USING btree (workflow_instance_id);


--
-- Name: ix_alumni_records_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_academic_year ON public.alumni_records USING btree (academic_year);


--
-- Name: ix_alumni_records_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_created_at ON public.alumni_records USING btree (created_at);


--
-- Name: ix_alumni_records_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_email ON public.alumni_records USING btree (email);


--
-- Name: ix_alumni_records_exit_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_exit_request_id ON public.alumni_records USING btree (exit_request_id);


--
-- Name: ix_alumni_records_full_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_full_name ON public.alumni_records USING btree (full_name);


--
-- Name: ix_alumni_records_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_institution_id ON public.alumni_records USING btree (institution_id);


--
-- Name: ix_alumni_records_left_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_left_on ON public.alumni_records USING btree (left_on);


--
-- Name: ix_alumni_records_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_programme_id ON public.alumni_records USING btree (programme_id);


--
-- Name: ix_alumni_records_roll_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_roll_number ON public.alumni_records USING btree (roll_number);


--
-- Name: ix_alumni_records_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_section_id ON public.alumni_records USING btree (section_id);


--
-- Name: ix_alumni_records_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_alumni_records_student_id ON public.alumni_records USING btree (student_id);


--
-- Name: ix_api_keys_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_keys_institution_id ON public.api_keys USING btree (institution_id);


--
-- Name: ix_api_keys_key_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_keys_key_hash ON public.api_keys USING btree (key_hash);


--
-- Name: ix_api_keys_key_prefix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_keys_key_prefix ON public.api_keys USING btree (key_prefix);


--
-- Name: ix_artifacts_entity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_entity ON public.artifacts USING btree (institution_id, entity_type, entity_id);


--
-- Name: ix_artifacts_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_institution_id ON public.artifacts USING btree (institution_id);


--
-- Name: ix_artifacts_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_kind ON public.artifacts USING btree (institution_id, kind);


--
-- Name: ix_artifacts_owner_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_owner_id ON public.artifacts USING btree (owner_id);


--
-- Name: ix_artifacts_sha256; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_sha256 ON public.artifacts USING btree (sha256);


--
-- Name: ix_attendance_audit_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_audit_institution_id ON public.attendance_audit USING btree (institution_id);


--
-- Name: ix_attendance_decisions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_decisions_institution_id ON public.attendance_decisions USING btree (institution_id);


--
-- Name: ix_attendance_records_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_records_institution ON public.attendance_records USING btree (institution_id);


--
-- Name: ix_attendance_records_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_records_institution_id ON public.attendance_records USING btree (institution_id);


--
-- Name: ix_attendance_sessions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_sessions_institution_id ON public.attendance_sessions USING btree (institution_id);


--
-- Name: ix_attendance_sessions_term; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_sessions_term ON public.attendance_sessions USING btree (term_id);


--
-- Name: ix_attendance_summary_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_summary_institution ON public.attendance_summary USING btree (institution_id);


--
-- Name: ix_attendance_summary_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attendance_summary_institution_id ON public.attendance_summary USING btree (institution_id);


--
-- Name: ix_audit_logs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_institution_id ON public.audit_logs USING btree (institution_id);


--
-- Name: ix_authority_documents_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_authority_documents_institution_id ON public.authority_documents USING btree (institution_id);


--
-- Name: ix_authority_documents_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_authority_documents_status ON public.authority_documents USING btree (institution_id, status);


--
-- Name: ix_authority_documents_supersedes; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_authority_documents_supersedes ON public.authority_documents USING btree (supersedes_id);


--
-- Name: ix_authority_documents_tenant_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_authority_documents_tenant_type ON public.authority_documents USING btree (institution_id, document_type);


--
-- Name: ix_board_commands_board_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_commands_board_status ON public.board_commands USING btree (board_id, status);


--
-- Name: ix_board_commands_institution_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_commands_institution_created ON public.board_commands USING btree (institution_id, created_at DESC);


--
-- Name: ix_board_commands_profile_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_commands_profile_created ON public.board_commands USING btree (board_profile_id, created_at DESC);


--
-- Name: ix_board_configs_board_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_configs_board_id ON public.board_configs USING btree (board_id);


--
-- Name: ix_board_configs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_configs_institution_id ON public.board_configs USING btree (institution_id);


--
-- Name: ix_board_drift_logs_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_drift_logs_institution ON public.board_drift_logs USING btree (institution_id);


--
-- Name: ix_board_drift_logs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_drift_logs_institution_id ON public.board_drift_logs USING btree (institution_id);


--
-- Name: ix_board_heartbeats_board_recorded; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_heartbeats_board_recorded ON public.board_heartbeats USING btree (board_id, last_heartbeat_at);


--
-- Name: ix_board_heartbeats_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_heartbeats_institution ON public.board_heartbeats USING btree (institution_id);


--
-- Name: ix_board_heartbeats_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_heartbeats_institution_id ON public.board_heartbeats USING btree (institution_id);


--
-- Name: ix_board_heartbeats_last_heartbeat_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_heartbeats_last_heartbeat_at ON public.board_heartbeats USING btree (last_heartbeat_at);


--
-- Name: ix_board_profiles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_profiles_institution ON public.board_profiles USING btree (institution_id);


--
-- Name: ix_board_profiles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_profiles_institution_id ON public.board_profiles USING btree (institution_id);


--
-- Name: ix_board_update_logs_board_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_update_logs_board_id ON public.board_update_logs USING btree (board_id);


--
-- Name: ix_board_update_logs_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_update_logs_institution ON public.board_update_logs USING btree (institution_id);


--
-- Name: ix_board_update_logs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_board_update_logs_institution_id ON public.board_update_logs USING btree (institution_id);


--
-- Name: ix_bus_boardings_card_uid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_boardings_card_uid ON public.bus_boardings USING btree (card_uid);


--
-- Name: ix_bus_boardings_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_boardings_institution ON public.bus_boardings USING btree (institution_id);


--
-- Name: ix_bus_boardings_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_boardings_institution_id ON public.bus_boardings USING btree (institution_id);


--
-- Name: ix_bus_boardings_received_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_boardings_received_at ON public.bus_boardings USING btree (received_at);


--
-- Name: ix_bus_boardings_trip_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_boardings_trip_id ON public.bus_boardings USING btree (trip_id);


--
-- Name: ix_bus_devices_device_uid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_bus_devices_device_uid ON public.bus_devices USING btree (device_uid);


--
-- Name: ix_bus_devices_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_devices_institution ON public.bus_devices USING btree (institution_id);


--
-- Name: ix_bus_devices_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_devices_institution_id ON public.bus_devices USING btree (institution_id);


--
-- Name: ix_bus_positions_device_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_positions_device_id ON public.bus_positions USING btree (device_id);


--
-- Name: ix_bus_positions_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_positions_institution ON public.bus_positions USING btree (institution_id);


--
-- Name: ix_bus_positions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_positions_institution_id ON public.bus_positions USING btree (institution_id);


--
-- Name: ix_bus_tap_events_card_uid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_card_uid ON public.bus_tap_events USING btree (card_uid);


--
-- Name: ix_bus_tap_events_device_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_device_id ON public.bus_tap_events USING btree (device_id);


--
-- Name: ix_bus_tap_events_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_institution ON public.bus_tap_events USING btree (institution_id);


--
-- Name: ix_bus_tap_events_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_institution_id ON public.bus_tap_events USING btree (institution_id);


--
-- Name: ix_bus_tap_events_received_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_received_at ON public.bus_tap_events USING btree (received_at);


--
-- Name: ix_bus_tap_events_trip_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_tap_events_trip_id ON public.bus_tap_events USING btree (trip_id);


--
-- Name: ix_bus_trips_device_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_trips_device_id ON public.bus_trips USING btree (device_id);


--
-- Name: ix_bus_trips_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_trips_institution ON public.bus_trips USING btree (institution_id);


--
-- Name: ix_bus_trips_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_bus_trips_institution_id ON public.bus_trips USING btree (institution_id);


--
-- Name: ix_calendar_actions_due; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_actions_due ON public.calendar_actions USING btree (institution_id, trigger_date, trigger_time);


--
-- Name: ix_calendar_actions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_actions_institution_id ON public.calendar_actions USING btree (institution_id);


--
-- Name: ix_calendar_actions_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_actions_source ON public.calendar_actions USING btree (institution_id, source_code);


--
-- Name: ix_calendar_actions_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_actions_type ON public.calendar_actions USING btree (institution_id, action_type);


--
-- Name: ix_calendar_day_tasks_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_day_tasks_date ON public.calendar_day_tasks USING btree (institution_id, target_date);


--
-- Name: ix_calendar_day_tasks_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_day_tasks_institution_id ON public.calendar_day_tasks USING btree (institution_id);


--
-- Name: ix_calendar_day_tasks_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_day_tasks_type ON public.calendar_day_tasks USING btree (institution_id, task_type);


--
-- Name: ix_calendar_days_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_days_institution_id ON public.calendar_days USING btree (institution_id);


--
-- Name: ix_calendar_days_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_days_lookup ON public.calendar_days USING btree (institution_id, date);


--
-- Name: ix_calendar_days_range; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_days_range ON public.calendar_days USING btree (institution_id, date, ends_on);


--
-- Name: ix_calendar_declarations_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_declarations_category ON public.calendar_declarations USING btree (institution_id, category_code);


--
-- Name: ix_calendar_declarations_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_declarations_institution_id ON public.calendar_declarations USING btree (institution_id);


--
-- Name: ix_calendar_declarations_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_declarations_lookup ON public.calendar_declarations USING btree (institution_id, starts_on, ends_on);


--
-- Name: ix_calendar_declarations_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_declarations_scope ON public.calendar_declarations USING btree (institution_id, scope_type, scope_id);


--
-- Name: ix_calendar_declarations_timetable_version; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_declarations_timetable_version ON public.calendar_declarations USING btree (timetable_version_id);


--
-- Name: ix_calendar_sources_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calendar_sources_institution_id ON public.calendar_sources USING btree (institution_id);


--
-- Name: ix_campuses_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_campuses_institution_id ON public.campuses USING btree (institution_id);


--
-- Name: ix_campuses_tenant_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_campuses_tenant_active ON public.campuses USING btree (institution_id, is_active);


--
-- Name: ix_checklist_instances_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_created_at ON public.checklist_instances USING btree (created_at);


--
-- Name: ix_checklist_instances_family; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_family ON public.checklist_instances USING btree (family);


--
-- Name: ix_checklist_instances_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_institution_id ON public.checklist_instances USING btree (institution_id);


--
-- Name: ix_checklist_instances_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_status ON public.checklist_instances USING btree (status);


--
-- Name: ix_checklist_instances_subject_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_subject_id ON public.checklist_instances USING btree (subject_id);


--
-- Name: ix_checklist_instances_subject_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_subject_type ON public.checklist_instances USING btree (subject_type);


--
-- Name: ix_checklist_instances_template_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_instances_template_code ON public.checklist_instances USING btree (template_code);


--
-- Name: ix_checklist_items_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_items_instance_id ON public.checklist_items USING btree (instance_id);


--
-- Name: ix_checklist_items_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_items_institution_id ON public.checklist_items USING btree (institution_id);


--
-- Name: ix_checklist_items_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_items_status ON public.checklist_items USING btree (status);


--
-- Name: ix_checklist_templates_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_templates_code ON public.checklist_templates USING btree (code);


--
-- Name: ix_checklist_templates_family; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_templates_family ON public.checklist_templates USING btree (family);


--
-- Name: ix_checklist_templates_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_templates_institution_id ON public.checklist_templates USING btree (institution_id);


--
-- Name: ix_checklist_templates_module_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_checklist_templates_module_code ON public.checklist_templates USING btree (module_code);


--
-- Name: ix_course_outcomes_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_outcomes_institution ON public.course_outcomes USING btree (institution_id);


--
-- Name: ix_course_outcomes_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_outcomes_institution_id ON public.course_outcomes USING btree (institution_id);


--
-- Name: ix_courses_department; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_department ON public.courses USING btree (department_id);


--
-- Name: ix_courses_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_institution ON public.courses USING btree (institution_id);


--
-- Name: ix_courses_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_institution_id ON public.courses USING btree (institution_id);


--
-- Name: ix_departments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_departments_institution_id ON public.departments USING btree (institution_id);


--
-- Name: ix_device_tokens_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_device_tokens_institution_id ON public.device_tokens USING btree (institution_id);


--
-- Name: ix_device_tokens_token; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_device_tokens_token ON public.device_tokens USING btree (token);


--
-- Name: ix_device_tokens_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_device_tokens_user_id ON public.device_tokens USING btree (user_id);


--
-- Name: ix_devices_fingerprint; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_devices_fingerprint ON public.devices USING btree (device_fingerprint);


--
-- Name: ix_devices_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_devices_institution ON public.devices USING btree (institution_id);


--
-- Name: ix_devices_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_devices_institution_id ON public.devices USING btree (institution_id);


--
-- Name: ix_devices_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_devices_user ON public.devices USING btree (user_id);


--
-- Name: ix_discipline_categories_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_categories_code ON public.discipline_categories USING btree (code);


--
-- Name: ix_discipline_categories_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_categories_institution_id ON public.discipline_categories USING btree (institution_id);


--
-- Name: ix_discipline_records_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_created_at ON public.discipline_records USING btree (created_at);


--
-- Name: ix_discipline_records_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_institution_id ON public.discipline_records USING btree (institution_id);


--
-- Name: ix_discipline_records_occurred_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_occurred_on ON public.discipline_records USING btree (occurred_on);


--
-- Name: ix_discipline_records_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_status ON public.discipline_records USING btree (status);


--
-- Name: ix_discipline_records_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_student_id ON public.discipline_records USING btree (student_id);


--
-- Name: ix_discipline_records_type_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_records_type_id ON public.discipline_records USING btree (type_id);


--
-- Name: ix_discipline_types_category_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_types_category_id ON public.discipline_types USING btree (category_id);


--
-- Name: ix_discipline_types_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_types_code ON public.discipline_types USING btree (code);


--
-- Name: ix_discipline_types_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_types_institution_id ON public.discipline_types USING btree (institution_id);


--
-- Name: ix_discipline_types_severity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_discipline_types_severity ON public.discipline_types USING btree (severity);


--
-- Name: ix_dnd_registry_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dnd_registry_created_at ON public.dnd_registry USING btree (created_at);


--
-- Name: ix_dnd_registry_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dnd_registry_institution_id ON public.dnd_registry USING btree (institution_id);


--
-- Name: ix_dnd_registry_phone; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dnd_registry_phone ON public.dnd_registry USING btree (phone);


--
-- Name: ix_document_series_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_document_series_institution_id ON public.document_series USING btree (institution_id);


--
-- Name: ix_document_series_series_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_document_series_series_key ON public.document_series USING btree (series_key);


--
-- Name: ix_domain_events_aggregate_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_aggregate_id ON public.domain_events USING btree (aggregate_id);


--
-- Name: ix_domain_events_aggregate_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_aggregate_type ON public.domain_events USING btree (aggregate_type);


--
-- Name: ix_domain_events_dedupe_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_dedupe_key ON public.domain_events USING btree (dedupe_key);


--
-- Name: ix_domain_events_event_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_event_type ON public.domain_events USING btree (event_type);


--
-- Name: ix_domain_events_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_institution_id ON public.domain_events USING btree (institution_id);


--
-- Name: ix_domain_events_occurred_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_occurred_at ON public.domain_events USING btree (occurred_at);


--
-- Name: ix_domain_events_pending; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_pending ON public.domain_events USING btree (status, occurred_at);


--
-- Name: ix_domain_events_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_domain_events_status ON public.domain_events USING btree (status);


--
-- Name: ix_email_messages_campaign_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_campaign_id ON public.email_messages USING btree (campaign_id);


--
-- Name: ix_email_messages_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_event ON public.email_messages USING btree (event);


--
-- Name: ix_email_messages_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_institution_id ON public.email_messages USING btree (institution_id);


--
-- Name: ix_email_messages_queued_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_queued_at ON public.email_messages USING btree (queued_at);


--
-- Name: ix_email_messages_recipient; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_recipient ON public.email_messages USING btree (recipient);


--
-- Name: ix_email_messages_recipient_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_recipient_user_id ON public.email_messages USING btree (recipient_user_id);


--
-- Name: ix_email_messages_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_messages_status ON public.email_messages USING btree (status);


--
-- Name: ix_enrollment_import_queue_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollment_import_queue_institution_id ON public.enrollment_import_queue USING btree (institution_id);


--
-- Name: ix_enrollment_import_queue_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollment_import_queue_status ON public.enrollment_import_queue USING btree (status);


--
-- Name: ix_enrollment_import_queue_student; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollment_import_queue_student ON public.enrollment_import_queue USING btree (student_id);


--
-- Name: ix_enrollments_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_course ON public.enrollments USING btree (course_code);


--
-- Name: ix_enrollments_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_institution ON public.enrollments USING btree (institution_id);


--
-- Name: ix_enrollments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_institution_id ON public.enrollments USING btree (institution_id);


--
-- Name: ix_enrollments_section; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_section ON public.enrollments USING btree (section_id);


--
-- Name: ix_enrollments_student; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_student ON public.enrollments USING btree (student_id);


--
-- Name: ix_enrollments_term; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_term ON public.enrollments USING btree (term_id);


--
-- Name: ix_exam_cycles_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_academic_year ON public.exam_cycles USING btree (academic_year);


--
-- Name: ix_exam_cycles_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_created_at ON public.exam_cycles USING btree (created_at);


--
-- Name: ix_exam_cycles_exam_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_exam_date ON public.exam_cycles USING btree (exam_date);


--
-- Name: ix_exam_cycles_exam_type_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_exam_type_id ON public.exam_cycles USING btree (exam_type_id);


--
-- Name: ix_exam_cycles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_institution_id ON public.exam_cycles USING btree (institution_id);


--
-- Name: ix_exam_cycles_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_programme_id ON public.exam_cycles USING btree (programme_id);


--
-- Name: ix_exam_cycles_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_section_id ON public.exam_cycles USING btree (section_id);


--
-- Name: ix_exam_cycles_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_status ON public.exam_cycles USING btree (status);


--
-- Name: ix_exam_cycles_term_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_term_id ON public.exam_cycles USING btree (term_id);


--
-- Name: ix_exam_cycles_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_workflow_code ON public.exam_cycles USING btree (workflow_code);


--
-- Name: ix_exam_cycles_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_cycles_workflow_instance_id ON public.exam_cycles USING btree (workflow_instance_id);


--
-- Name: ix_exam_marks_exam_cycle_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_marks_exam_cycle_id ON public.exam_marks USING btree (exam_cycle_id);


--
-- Name: ix_exam_marks_exam_subject_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_marks_exam_subject_id ON public.exam_marks USING btree (exam_subject_id);


--
-- Name: ix_exam_marks_grade; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_marks_grade ON public.exam_marks USING btree (grade);


--
-- Name: ix_exam_marks_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_marks_institution_id ON public.exam_marks USING btree (institution_id);


--
-- Name: ix_exam_marks_registration_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_marks_registration_id ON public.exam_marks USING btree (registration_id);


--
-- Name: ix_exam_registrations_exam_cycle_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_registrations_exam_cycle_id ON public.exam_registrations USING btree (exam_cycle_id);


--
-- Name: ix_exam_registrations_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_registrations_institution_id ON public.exam_registrations USING btree (institution_id);


--
-- Name: ix_exam_registrations_roll_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_registrations_roll_number ON public.exam_registrations USING btree (roll_number);


--
-- Name: ix_exam_registrations_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_registrations_student_id ON public.exam_registrations USING btree (student_id);


--
-- Name: ix_exam_seating_exam_cycle_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_seating_exam_cycle_id ON public.exam_seating USING btree (exam_cycle_id);


--
-- Name: ix_exam_seating_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_seating_institution_id ON public.exam_seating USING btree (institution_id);


--
-- Name: ix_exam_seating_registration_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_seating_registration_id ON public.exam_seating USING btree (registration_id);


--
-- Name: ix_exam_seating_room_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_seating_room_id ON public.exam_seating USING btree (room_id);


--
-- Name: ix_exam_series_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_series_institution_id ON public.exam_series USING btree (institution_id);


--
-- Name: ix_exam_series_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_series_lookup ON public.exam_series USING btree (institution_id, starts_on, ends_on);


--
-- Name: ix_exam_series_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_series_status ON public.exam_series USING btree (institution_id, status);


--
-- Name: ix_exam_series_tenant_term; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_series_tenant_term ON public.exam_series USING btree (institution_id, term_id);


--
-- Name: ix_exam_sessions_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_sessions_date ON public.exam_sessions USING btree (institution_id, exam_date);


--
-- Name: ix_exam_sessions_declaration; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_sessions_declaration ON public.exam_sessions USING btree (declaration_id);


--
-- Name: ix_exam_sessions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_sessions_institution_id ON public.exam_sessions USING btree (institution_id);


--
-- Name: ix_exam_sessions_room_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_sessions_room_date ON public.exam_sessions USING btree (institution_id, room_id, exam_date);


--
-- Name: ix_exam_sessions_series; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_sessions_series ON public.exam_sessions USING btree (institution_id, exam_series_id);


--
-- Name: ix_exam_subjects_exam_cycle_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_subjects_exam_cycle_id ON public.exam_subjects USING btree (exam_cycle_id);


--
-- Name: ix_exam_subjects_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_subjects_institution_id ON public.exam_subjects USING btree (institution_id);


--
-- Name: ix_exam_subjects_subject_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_subjects_subject_code ON public.exam_subjects USING btree (subject_code);


--
-- Name: ix_exam_types_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_types_code ON public.exam_types USING btree (code);


--
-- Name: ix_exam_types_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exam_types_institution_id ON public.exam_types USING btree (institution_id);


--
-- Name: ix_exit_clearances_exit_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_clearances_exit_request_id ON public.exit_clearances USING btree (exit_request_id);


--
-- Name: ix_exit_clearances_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_clearances_institution_id ON public.exit_clearances USING btree (institution_id);


--
-- Name: ix_exit_clearances_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_clearances_kind ON public.exit_clearances USING btree (kind);


--
-- Name: ix_exit_documents_exit_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_exit_request_id ON public.exit_documents USING btree (exit_request_id);


--
-- Name: ix_exit_documents_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_institution_id ON public.exit_documents USING btree (institution_id);


--
-- Name: ix_exit_documents_issued_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_issued_at ON public.exit_documents USING btree (issued_at);


--
-- Name: ix_exit_documents_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_kind ON public.exit_documents USING btree (kind);


--
-- Name: ix_exit_documents_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_number ON public.exit_documents USING btree (number);


--
-- Name: ix_exit_documents_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_documents_student_id ON public.exit_documents USING btree (student_id);


--
-- Name: ix_exit_requests_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_institution_id ON public.exit_requests USING btree (institution_id);


--
-- Name: ix_exit_requests_requested_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_requested_at ON public.exit_requests USING btree (requested_at);


--
-- Name: ix_exit_requests_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_status ON public.exit_requests USING btree (status);


--
-- Name: ix_exit_requests_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_student_id ON public.exit_requests USING btree (student_id);


--
-- Name: ix_exit_requests_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_workflow_code ON public.exit_requests USING btree (workflow_code);


--
-- Name: ix_exit_requests_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_exit_requests_workflow_instance_id ON public.exit_requests USING btree (workflow_instance_id);


--
-- Name: ix_faculty_allocations_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_allocations_institution_id ON public.faculty_allocations USING btree (institution_id);


--
-- Name: ix_faculty_allocations_term; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_allocations_term ON public.faculty_allocations USING btree (term_id);


--
-- Name: ix_faculty_period_alerts_faculty_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_period_alerts_faculty_id ON public.faculty_period_alerts USING btree (faculty_id);


--
-- Name: ix_faculty_period_alerts_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_period_alerts_institution_id ON public.faculty_period_alerts USING btree (institution_id);


--
-- Name: ix_faculty_period_alerts_timetable_slot_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_period_alerts_timetable_slot_id ON public.faculty_period_alerts USING btree (timetable_slot_id);


--
-- Name: ix_faculty_pins_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_pins_institution ON public.faculty_pins USING btree (institution_id);


--
-- Name: ix_faculty_pins_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_pins_institution_id ON public.faculty_pins USING btree (institution_id);


--
-- Name: ix_faculty_pins_pin_lookup_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_pins_pin_lookup_hash ON public.faculty_pins USING btree (pin_lookup_hash);


--
-- Name: ix_faculty_profiles_department; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_profiles_department ON public.faculty_profiles USING btree (department_id);


--
-- Name: ix_faculty_profiles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_profiles_institution ON public.faculty_profiles USING btree (institution_id);


--
-- Name: ix_faculty_profiles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_faculty_profiles_institution_id ON public.faculty_profiles USING btree (institution_id);


--
-- Name: ix_fee_adjustments_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_academic_year ON public.fee_adjustments USING btree (academic_year);


--
-- Name: ix_fee_adjustments_agreement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_agreement_id ON public.fee_adjustments USING btree (agreement_id);


--
-- Name: ix_fee_adjustments_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_created_at ON public.fee_adjustments USING btree (created_at);


--
-- Name: ix_fee_adjustments_head_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_head_id ON public.fee_adjustments USING btree (head_id);


--
-- Name: ix_fee_adjustments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_institution_id ON public.fee_adjustments USING btree (institution_id);


--
-- Name: ix_fee_adjustments_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_adjustments_student_id ON public.fee_adjustments USING btree (student_id);


--
-- Name: ix_fee_agreement_lines_agreement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreement_lines_agreement_id ON public.fee_agreement_lines USING btree (agreement_id);


--
-- Name: ix_fee_agreement_lines_head_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreement_lines_head_id ON public.fee_agreement_lines USING btree (head_id);


--
-- Name: ix_fee_agreement_lines_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreement_lines_institution_id ON public.fee_agreement_lines USING btree (institution_id);


--
-- Name: ix_fee_agreements_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_academic_year ON public.fee_agreements USING btree (academic_year);


--
-- Name: ix_fee_agreements_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_admission_id ON public.fee_agreements USING btree (admission_id);


--
-- Name: ix_fee_agreements_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_institution_id ON public.fee_agreements USING btree (institution_id);


--
-- Name: ix_fee_agreements_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_status ON public.fee_agreements USING btree (status);


--
-- Name: ix_fee_agreements_structure_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_structure_id ON public.fee_agreements USING btree (structure_id);


--
-- Name: ix_fee_agreements_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_agreements_student_id ON public.fee_agreements USING btree (student_id);


--
-- Name: ix_fee_firms_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_firms_code ON public.fee_firms USING btree (code);


--
-- Name: ix_fee_firms_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_firms_institution_id ON public.fee_firms USING btree (institution_id);


--
-- Name: ix_fee_heads_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_heads_code ON public.fee_heads USING btree (code);


--
-- Name: ix_fee_heads_firm_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_heads_firm_id ON public.fee_heads USING btree (firm_id);


--
-- Name: ix_fee_heads_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_heads_institution_id ON public.fee_heads USING btree (institution_id);


--
-- Name: ix_fee_instalments_agreement; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_instalments_agreement ON public.fee_instalments USING btree (agreement_id);


--
-- Name: ix_fee_instalments_due; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_instalments_due ON public.fee_instalments USING btree (due_date);


--
-- Name: ix_fee_instalments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_instalments_institution_id ON public.fee_instalments USING btree (institution_id);


--
-- Name: ix_fee_receipts_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_academic_year ON public.fee_receipts USING btree (academic_year);


--
-- Name: ix_fee_receipts_agreement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_agreement_id ON public.fee_receipts USING btree (agreement_id);


--
-- Name: ix_fee_receipts_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_campus_id ON public.fee_receipts USING btree (campus_id);


--
-- Name: ix_fee_receipts_head_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_head_id ON public.fee_receipts USING btree (head_id);


--
-- Name: ix_fee_receipts_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_institution_id ON public.fee_receipts USING btree (institution_id);


--
-- Name: ix_fee_receipts_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_number ON public.fee_receipts USING btree (number);


--
-- Name: ix_fee_receipts_period_label; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_period_label ON public.fee_receipts USING btree (period_label);


--
-- Name: ix_fee_receipts_received_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_received_at ON public.fee_receipts USING btree (received_at);


--
-- Name: ix_fee_receipts_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_receipts_student_id ON public.fee_receipts USING btree (student_id);


--
-- Name: ix_fee_refunds_agreement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_agreement_id ON public.fee_refunds USING btree (agreement_id);


--
-- Name: ix_fee_refunds_head_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_head_id ON public.fee_refunds USING btree (head_id);


--
-- Name: ix_fee_refunds_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_institution_id ON public.fee_refunds USING btree (institution_id);


--
-- Name: ix_fee_refunds_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_receipt_id ON public.fee_refunds USING btree (receipt_id);


--
-- Name: ix_fee_refunds_requested_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_requested_at ON public.fee_refunds USING btree (requested_at);


--
-- Name: ix_fee_refunds_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_status ON public.fee_refunds USING btree (status);


--
-- Name: ix_fee_refunds_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_student_id ON public.fee_refunds USING btree (student_id);


--
-- Name: ix_fee_refunds_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_workflow_code ON public.fee_refunds USING btree (workflow_code);


--
-- Name: ix_fee_refunds_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_refunds_workflow_instance_id ON public.fee_refunds USING btree (workflow_instance_id);


--
-- Name: ix_fee_structure_lines_head_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structure_lines_head_id ON public.fee_structure_lines USING btree (head_id);


--
-- Name: ix_fee_structure_lines_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structure_lines_institution_id ON public.fee_structure_lines USING btree (institution_id);


--
-- Name: ix_fee_structure_lines_structure_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structure_lines_structure_id ON public.fee_structure_lines USING btree (structure_id);


--
-- Name: ix_fee_structures_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structures_academic_year ON public.fee_structures USING btree (academic_year);


--
-- Name: ix_fee_structures_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structures_campus_id ON public.fee_structures USING btree (campus_id);


--
-- Name: ix_fee_structures_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structures_code ON public.fee_structures USING btree (code);


--
-- Name: ix_fee_structures_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structures_institution_id ON public.fee_structures USING btree (institution_id);


--
-- Name: ix_fee_structures_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_fee_structures_programme_id ON public.fee_structures USING btree (programme_id);


--
-- Name: ix_firmware_releases_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_firmware_releases_status_created ON public.firmware_releases USING btree (status, created_at DESC);


--
-- Name: ix_grade_bands_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_bands_code ON public.grade_bands USING btree (code);


--
-- Name: ix_grade_bands_grade_scale_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_bands_grade_scale_id ON public.grade_bands USING btree (grade_scale_id);


--
-- Name: ix_grade_bands_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_bands_institution_id ON public.grade_bands USING btree (institution_id);


--
-- Name: ix_grade_bands_range; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_bands_range ON public.grade_bands USING btree (grade_scale_id, min_percentage);


--
-- Name: ix_grade_scales_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_scales_code ON public.grade_scales USING btree (code);


--
-- Name: ix_grade_scales_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_scales_institution_id ON public.grade_scales USING btree (institution_id);


--
-- Name: ix_grade_scales_scope_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_scales_scope_id ON public.grade_scales USING btree (scope_id);


--
-- Name: ix_group_members_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_group_members_user ON public.institution_user_group_members USING btree (institution_id, user_id);


--
-- Name: ix_institution_clients_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_clients_institution_id ON public.institution_clients USING btree (institution_id);


--
-- Name: ix_institution_clients_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_clients_tenant ON public.institution_clients USING btree (institution_id);


--
-- Name: ix_institution_domains_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_domains_institution ON public.institution_domains USING btree (institution_id);


--
-- Name: ix_institution_domains_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_domains_institution_id ON public.institution_domains USING btree (institution_id);


--
-- Name: ix_institution_function_override_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_function_override_tenant ON public.institution_function_overrides USING btree (institution_id);


--
-- Name: ix_institution_function_overrides_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_function_overrides_institution_id ON public.institution_function_overrides USING btree (institution_id);


--
-- Name: ix_institution_modules_access_mode; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_modules_access_mode ON public.institution_modules USING btree (institution_id, access_mode);


--
-- Name: ix_institution_modules_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_modules_institution ON public.institution_modules USING btree (institution_id);


--
-- Name: ix_institution_modules_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_modules_institution_id ON public.institution_modules USING btree (institution_id);


--
-- Name: ix_institution_persona_presence_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_persona_presence_institution_id ON public.institution_persona_presence USING btree (institution_id);


--
-- Name: ix_institution_persona_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_persona_tenant ON public.institution_persona_presence USING btree (institution_id);


--
-- Name: ix_institution_role_permissions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_role_permissions_institution_id ON public.institution_role_permissions USING btree (institution_id);


--
-- Name: ix_institution_role_permissions_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_role_permissions_role ON public.institution_role_permissions USING btree (institution_id, role_key);


--
-- Name: ix_institution_roles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_roles_institution ON public.institution_roles USING btree (institution_id);


--
-- Name: ix_institution_roles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_roles_institution_id ON public.institution_roles USING btree (institution_id);


--
-- Name: ix_institution_roles_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_roles_key ON public.institution_roles USING btree (institution_id, role_key);


--
-- Name: ix_institution_settings_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_settings_institution_id ON public.institution_settings USING btree (institution_id);


--
-- Name: ix_institution_settings_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_settings_key ON public.institution_settings USING btree (key);


--
-- Name: ix_institution_settings_scope_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_settings_scope_id ON public.institution_settings USING btree (scope_id);


--
-- Name: ix_institution_settings_scope_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_settings_scope_type ON public.institution_settings USING btree (scope_type);


--
-- Name: ix_institution_user_group_members_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_user_group_members_institution ON public.institution_user_group_members USING btree (institution_id);


--
-- Name: ix_institution_user_group_roles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_user_group_roles_institution ON public.institution_user_group_roles USING btree (institution_id);


--
-- Name: ix_institution_user_groups_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_institution_user_groups_institution ON public.institution_user_groups USING btree (institution_id);


--
-- Name: ix_lab_experiments_course_reg; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_lab_experiments_course_reg ON public.lab_experiments USING btree (course_code, regulation_id);


--
-- Name: ix_lab_experiments_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_lab_experiments_institution ON public.lab_experiments USING btree (institution_id);


--
-- Name: ix_lab_experiments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_lab_experiments_institution_id ON public.lab_experiments USING btree (institution_id);


--
-- Name: ix_leave_requests_faculty; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_leave_requests_faculty ON public.leave_requests USING btree (faculty_id);


--
-- Name: ix_leave_requests_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_leave_requests_institution_id ON public.leave_requests USING btree (institution_id);


--
-- Name: ix_leave_requests_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_leave_requests_status ON public.leave_requests USING btree (status);


--
-- Name: ix_media_push_next_fire; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_media_push_next_fire ON public.media_push_sessions USING btree (next_fire_at);


--
-- Name: ix_media_push_sessions_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_media_push_sessions_institution ON public.media_push_sessions USING btree (institution_id);


--
-- Name: ix_media_push_sessions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_media_push_sessions_institution_id ON public.media_push_sessions USING btree (institution_id);


--
-- Name: ix_media_push_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_media_push_status ON public.media_push_sessions USING btree (status);


--
-- Name: ix_module_seat_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_module_seat_user ON public.module_seats USING btree (user_id);


--
-- Name: ix_module_seats_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_module_seats_institution_id ON public.module_seats USING btree (institution_id);


--
-- Name: ix_notification_audience_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_audience_institution_id ON public.notification_audience USING btree (institution_id);


--
-- Name: ix_notification_audience_members_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_audience_members_institution_id ON public.notification_audience_members USING btree (institution_id);


--
-- Name: ix_notification_channels_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_channels_event ON public.notification_channels USING btree (event);


--
-- Name: ix_notification_channels_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_channels_institution_id ON public.notification_channels USING btree (institution_id);


--
-- Name: ix_notification_channels_scope_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_channels_scope_id ON public.notification_channels USING btree (scope_id);


--
-- Name: ix_notification_deliveries_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_deliveries_institution_id ON public.notification_deliveries USING btree (institution_id);


--
-- Name: ix_notification_metrics_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_metrics_institution_id ON public.notification_metrics USING btree (institution_id);


--
-- Name: ix_notification_preferences_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_preferences_institution_id ON public.notification_preferences USING btree (institution_id);


--
-- Name: ix_notifications_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_institution_id ON public.notifications USING btree (institution_id);


--
-- Name: ix_org_assignment_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_org_assignment_user ON public.scope_assignments USING btree (user_id);


--
-- Name: ix_org_assignments_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_org_assignments_institution_id ON public.scope_assignments USING btree (institution_id);


--
-- Name: ix_org_unit_parent; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_org_unit_parent ON public.scope_nodes USING btree (parent_id);


--
-- Name: ix_org_units_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_org_units_institution_id ON public.scope_nodes USING btree (institution_id);


--
-- Name: ix_period_grids_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_period_grids_institution_id ON public.period_grids USING btree (institution_id);


--
-- Name: ix_period_grids_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_period_grids_scope ON public.period_grids USING btree (institution_id, scope_type, scope_id);


--
-- Name: ix_periods_grid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_periods_grid ON public.periods USING btree (grid_id, sort_order);


--
-- Name: ix_periods_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_periods_institution_id ON public.periods USING btree (institution_id);


--
-- Name: ix_platform_audit_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_platform_audit_action ON public.platform_audit_events USING btree (action);


--
-- Name: ix_platform_audit_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_platform_audit_actor ON public.platform_audit_events USING btree (actor_id);


--
-- Name: ix_platform_audit_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_platform_audit_created ON public.platform_audit_events USING btree (created_at);


--
-- Name: ix_platform_audit_events_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_platform_audit_events_institution_id ON public.platform_audit_events USING btree (institution_id);


--
-- Name: ix_platform_audit_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_platform_audit_tenant ON public.platform_audit_events USING btree (institution_id);


--
-- Name: ix_programs_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_programs_institution ON public.programs USING btree (institution_id);


--
-- Name: ix_programs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_programs_institution_id ON public.programs USING btree (institution_id);


--
-- Name: ix_regulations_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_regulations_institution ON public.regulations USING btree (institution_id);


--
-- Name: ix_regulations_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_regulations_institution_id ON public.regulations USING btree (institution_id);


--
-- Name: ix_report_column_defs_group_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_column_defs_group_name ON public.report_column_defs USING btree (group_name);


--
-- Name: ix_report_column_defs_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_column_defs_institution_id ON public.report_column_defs USING btree (institution_id);


--
-- Name: ix_report_column_defs_report_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_column_defs_report_code ON public.report_column_defs USING btree (report_code);


--
-- Name: ix_report_definitions_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_definitions_code ON public.report_definitions USING btree (code);


--
-- Name: ix_report_definitions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_definitions_institution_id ON public.report_definitions USING btree (institution_id);


--
-- Name: ix_report_definitions_module_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_definitions_module_code ON public.report_definitions USING btree (module_code);


--
-- Name: ix_report_definitions_scope_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_definitions_scope_id ON public.report_definitions USING btree (scope_id);


--
-- Name: ix_report_saved_views_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_saved_views_institution_id ON public.report_saved_views USING btree (institution_id);


--
-- Name: ix_report_saved_views_report_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_saved_views_report_code ON public.report_saved_views USING btree (report_code);


--
-- Name: ix_report_saved_views_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_saved_views_user_id ON public.report_saved_views USING btree (user_id);


--
-- Name: ix_report_templates_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_templates_institution_id ON public.report_templates USING btree (institution_id);


--
-- Name: ix_report_templates_report_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_report_templates_report_code ON public.report_templates USING btree (report_code);


--
-- Name: ix_resources_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_resources_institution_id ON public.resources USING btree (institution_id);


--
-- Name: ix_role_bundles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_role_bundles_institution_id ON public.role_bundles USING btree (institution_id);


--
-- Name: ix_role_capabilities_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_role_capabilities_institution ON public.role_capabilities USING btree (institution_id);


--
-- Name: ix_role_capabilities_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_role_capabilities_institution_id ON public.role_capabilities USING btree (institution_id);


--
-- Name: ix_role_capability_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_role_capability_role ON public.role_capability_overrides USING btree (institution_id, role_key);


--
-- Name: ix_room_spaces_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_room_spaces_institution_id ON public.room_spaces USING btree (institution_id);


--
-- Name: ix_rooms_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rooms_campus_id ON public.rooms USING btree (campus_id);


--
-- Name: ix_rooms_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rooms_institution_id ON public.rooms USING btree (institution_id);


--
-- Name: ix_scope_nodes_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_scope_nodes_campus_id ON public.scope_nodes USING btree (campus_id);


--
-- Name: ix_scope_nodes_department_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_scope_nodes_department_id ON public.scope_nodes USING btree (department_id);


--
-- Name: ix_scope_nodes_program_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_scope_nodes_program_id ON public.scope_nodes USING btree (program_id);


--
-- Name: ix_scope_nodes_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_scope_nodes_section_id ON public.scope_nodes USING btree (section_id);


--
-- Name: ix_sections_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sections_institution ON public.sections USING btree (institution_id);


--
-- Name: ix_sections_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sections_institution_id ON public.sections USING btree (institution_id);


--
-- Name: ix_sections_program; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sections_program ON public.sections USING btree (program_id);


--
-- Name: ix_sections_term; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sections_term ON public.sections USING btree (term_id);


--
-- Name: ix_security_events_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_security_events_institution_id ON public.security_events USING btree (institution_id);


--
-- Name: ix_session_attendees_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_session_attendees_institution_id ON public.session_attendees USING btree (institution_id);


--
-- Name: ix_sessions_academic_semester; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sessions_academic_semester ON public.attendance_sessions USING btree (academic_year, semester);


--
-- Name: ix_sessions_board_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sessions_board_id ON public.attendance_sessions USING btree (board_id);


--
-- Name: ix_slot_definitions_inst_sort; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_slot_definitions_inst_sort ON public.slot_definitions USING btree (institution_id, sort_order);


--
-- Name: ix_slot_definitions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_slot_definitions_institution_id ON public.slot_definitions USING btree (institution_id);


--
-- Name: ix_sms_messages_campaign_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_campaign_id ON public.sms_messages USING btree (campaign_id);


--
-- Name: ix_sms_messages_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_event ON public.sms_messages USING btree (event);


--
-- Name: ix_sms_messages_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_institution_id ON public.sms_messages USING btree (institution_id);


--
-- Name: ix_sms_messages_phone; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_phone ON public.sms_messages USING btree (phone);


--
-- Name: ix_sms_messages_queued_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_queued_at ON public.sms_messages USING btree (queued_at);


--
-- Name: ix_sms_messages_recipient_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_recipient_user_id ON public.sms_messages USING btree (recipient_user_id);


--
-- Name: ix_sms_messages_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sms_messages_status ON public.sms_messages USING btree (status);


--
-- Name: ix_stored_notifications_event_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stored_notifications_event_id ON public.stored_notifications USING btree (event_id);


--
-- Name: ix_stored_notifications_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stored_notifications_institution ON public.stored_notifications USING btree (institution_id);


--
-- Name: ix_stored_notifications_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stored_notifications_institution_id ON public.stored_notifications USING btree (institution_id);


--
-- Name: ix_stored_notifications_notification_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stored_notifications_notification_id ON public.stored_notifications USING btree (notification_id);


--
-- Name: ix_stored_notifications_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stored_notifications_user_id ON public.stored_notifications USING btree (user_id);


--
-- Name: ix_student_additional_info_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_additional_info_admission ON public.student_additional_info USING btree (admission_id);


--
-- Name: ix_student_additional_info_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_additional_info_institution_id ON public.student_additional_info USING btree (institution_id);


--
-- Name: ix_student_addresses_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_addresses_admission ON public.student_addresses USING btree (admission_id);


--
-- Name: ix_student_addresses_admission_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_addresses_admission_kind ON public.student_addresses USING btree (admission_id, kind);


--
-- Name: ix_student_addresses_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_addresses_institution_id ON public.student_addresses USING btree (institution_id);


--
-- Name: ix_student_documents_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_documents_admission_id ON public.student_documents USING btree (admission_id);


--
-- Name: ix_student_documents_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_documents_institution_id ON public.student_documents USING btree (institution_id);


--
-- Name: ix_student_family_photos_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_family_photos_admission_id ON public.student_family_photos USING btree (admission_id);


--
-- Name: ix_student_family_photos_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_family_photos_institution_id ON public.student_family_photos USING btree (institution_id);


--
-- Name: ix_student_guardians_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_guardians_admission ON public.student_guardians USING btree (admission_id);


--
-- Name: ix_student_guardians_admission_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_guardians_admission_active ON public.student_guardians USING btree (admission_id, deleted_at);


--
-- Name: ix_student_guardians_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_guardians_institution_id ON public.student_guardians USING btree (institution_id);


--
-- Name: ix_student_illness_records_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_illness_records_admission ON public.student_illness_records USING btree (admission_id);


--
-- Name: ix_student_illness_records_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_illness_records_admission_id ON public.student_illness_records USING btree (admission_id);


--
-- Name: ix_student_illness_records_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_illness_records_institution_id ON public.student_illness_records USING btree (institution_id);


--
-- Name: ix_student_medical_notes_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_medical_notes_admission_id ON public.student_medical_notes USING btree (admission_id);


--
-- Name: ix_student_medical_notes_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_medical_notes_institution_id ON public.student_medical_notes USING btree (institution_id);


--
-- Name: ix_student_medical_observations_admission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_medical_observations_admission ON public.student_medical_observations USING btree (admission_id);


--
-- Name: ix_student_medical_observations_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_medical_observations_admission_id ON public.student_medical_observations USING btree (admission_id);


--
-- Name: ix_student_medical_observations_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_medical_observations_institution_id ON public.student_medical_observations USING btree (institution_id);


--
-- Name: ix_student_notes_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_notes_admission_id ON public.student_notes USING btree (admission_id);


--
-- Name: ix_student_notes_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_notes_institution_id ON public.student_notes USING btree (institution_id);


--
-- Name: ix_student_office_flags_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_office_flags_admission_id ON public.student_office_flags USING btree (admission_id);


--
-- Name: ix_student_office_flags_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_office_flags_institution_id ON public.student_office_flags USING btree (institution_id);


--
-- Name: ix_student_office_use_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_student_office_use_admission_id ON public.student_office_use USING btree (admission_id);


--
-- Name: ix_student_office_use_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_office_use_institution_id ON public.student_office_use USING btree (institution_id);


--
-- Name: ix_student_profiles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_profiles_institution ON public.student_profiles USING btree (institution_id);


--
-- Name: ix_student_profiles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_profiles_institution_id ON public.student_profiles USING btree (institution_id);


--
-- Name: ix_student_profiles_section; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_profiles_section ON public.student_profiles USING btree (section_id);


--
-- Name: ix_student_profiles_tenant_roll; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_student_profiles_tenant_roll ON public.student_profiles USING btree (institution_id, roll_number);


--
-- Name: ix_student_profiles_tenant_user; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_student_profiles_tenant_user ON public.student_profiles USING btree (institution_id, user_id);


--
-- Name: ix_student_promotions_from_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_from_programme_id ON public.student_promotions USING btree (from_programme_id);


--
-- Name: ix_student_promotions_from_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_from_section_id ON public.student_promotions USING btree (from_section_id);


--
-- Name: ix_student_promotions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_institution_id ON public.student_promotions USING btree (institution_id);


--
-- Name: ix_student_promotions_new_roll_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_new_roll_number ON public.student_promotions USING btree (new_roll_number);


--
-- Name: ix_student_promotions_requested_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_requested_at ON public.student_promotions USING btree (requested_at);


--
-- Name: ix_student_promotions_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_status ON public.student_promotions USING btree (status);


--
-- Name: ix_student_promotions_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_student_id ON public.student_promotions USING btree (student_id);


--
-- Name: ix_student_promotions_to_academic_year; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_to_academic_year ON public.student_promotions USING btree (to_academic_year);


--
-- Name: ix_student_promotions_to_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_to_programme_id ON public.student_promotions USING btree (to_programme_id);


--
-- Name: ix_student_promotions_to_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_to_section_id ON public.student_promotions USING btree (to_section_id);


--
-- Name: ix_student_promotions_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_workflow_code ON public.student_promotions USING btree (workflow_code);


--
-- Name: ix_student_promotions_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_promotions_workflow_instance_id ON public.student_promotions USING btree (workflow_instance_id);


--
-- Name: ix_student_siblings_admission_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_siblings_admission_id ON public.student_siblings USING btree (admission_id);


--
-- Name: ix_student_siblings_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_siblings_institution_id ON public.student_siblings USING btree (institution_id);


--
-- Name: ix_student_topic_bookmarks_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_topic_bookmarks_institution_id ON public.student_topic_bookmarks USING btree (institution_id);


--
-- Name: ix_student_topic_bookmarks_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_topic_bookmarks_student_id ON public.student_topic_bookmarks USING btree (student_id);


--
-- Name: ix_student_topic_bookmarks_topic_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_topic_bookmarks_topic_id ON public.student_topic_bookmarks USING btree (topic_id);


--
-- Name: ix_student_transfers_from_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_from_programme_id ON public.student_transfers USING btree (from_programme_id);


--
-- Name: ix_student_transfers_from_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_from_section_id ON public.student_transfers USING btree (from_section_id);


--
-- Name: ix_student_transfers_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_institution_id ON public.student_transfers USING btree (institution_id);


--
-- Name: ix_student_transfers_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_kind ON public.student_transfers USING btree (kind);


--
-- Name: ix_student_transfers_requested_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_requested_at ON public.student_transfers USING btree (requested_at);


--
-- Name: ix_student_transfers_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_status ON public.student_transfers USING btree (status);


--
-- Name: ix_student_transfers_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_student_id ON public.student_transfers USING btree (student_id);


--
-- Name: ix_student_transfers_to_programme_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_to_programme_id ON public.student_transfers USING btree (to_programme_id);


--
-- Name: ix_student_transfers_to_section_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_to_section_id ON public.student_transfers USING btree (to_section_id);


--
-- Name: ix_student_transfers_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_workflow_code ON public.student_transfers USING btree (workflow_code);


--
-- Name: ix_student_transfers_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_transfers_workflow_instance_id ON public.student_transfers USING btree (workflow_instance_id);


--
-- Name: ix_student_withdrawals_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_category ON public.student_withdrawals USING btree (category);


--
-- Name: ix_student_withdrawals_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_institution_id ON public.student_withdrawals USING btree (institution_id);


--
-- Name: ix_student_withdrawals_requested_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_requested_at ON public.student_withdrawals USING btree (requested_at);


--
-- Name: ix_student_withdrawals_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_status ON public.student_withdrawals USING btree (status);


--
-- Name: ix_student_withdrawals_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_student_id ON public.student_withdrawals USING btree (student_id);


--
-- Name: ix_student_withdrawals_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_workflow_code ON public.student_withdrawals USING btree (workflow_code);


--
-- Name: ix_student_withdrawals_workflow_instance_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_withdrawals_workflow_instance_id ON public.student_withdrawals USING btree (workflow_instance_id);


--
-- Name: ix_subject_syllabi_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_syllabi_institution ON public.subject_syllabi USING btree (institution_id);


--
-- Name: ix_subject_syllabi_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_syllabi_institution_id ON public.subject_syllabi USING btree (institution_id);


--
-- Name: ix_subject_syllabi_semester; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_syllabi_semester ON public.subject_syllabi USING btree (regulation_id, semester_number);


--
-- Name: ix_subject_textbooks_course_reg; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_textbooks_course_reg ON public.subject_textbooks USING btree (course_code, regulation_id);


--
-- Name: ix_subject_textbooks_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_textbooks_institution ON public.subject_textbooks USING btree (institution_id);


--
-- Name: ix_subject_textbooks_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_subject_textbooks_institution_id ON public.subject_textbooks USING btree (institution_id);


--
-- Name: ix_syllabus_topics_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_syllabus_topics_institution_id ON public.syllabus_topics USING btree (institution_id);


--
-- Name: ix_syllabus_topics_syllabus_unit_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_syllabus_topics_syllabus_unit_id ON public.syllabus_topics USING btree (syllabus_unit_id);


--
-- Name: ix_syllabus_units_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_syllabus_units_institution ON public.syllabus_units USING btree (institution_id);


--
-- Name: ix_syllabus_units_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_syllabus_units_institution_id ON public.syllabus_units USING btree (institution_id);


--
-- Name: ix_tenant_api_tokens_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_api_tokens_institution ON public.tenant_api_tokens USING btree (institution_id);


--
-- Name: ix_tenant_audit_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_audit_action ON public.tenant_audit_events USING btree (action);


--
-- Name: ix_tenant_audit_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_audit_created ON public.tenant_audit_events USING btree (created_at);


--
-- Name: ix_tenant_audit_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_audit_institution ON public.tenant_audit_events USING btree (institution_id);


--
-- Name: ix_tenant_audit_target; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_audit_target ON public.tenant_audit_events USING btree (target_id);


--
-- Name: ix_tenant_handover_onboarding_record; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_handover_onboarding_record ON public.tenant_handovers USING btree (onboarding_record_id);


--
-- Name: ix_tenant_onboarding_record_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_onboarding_record_institution ON public.tenant_onboarding_records USING btree (institution_id);


--
-- Name: ix_tenant_onboarding_record_supersedes; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_onboarding_record_supersedes ON public.tenant_onboarding_records USING btree (supersedes_id);


--
-- Name: ix_tenant_setup_drafts_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tenant_setup_drafts_institution_id ON public.tenant_setup_drafts USING btree (institution_id);


--
-- Name: ix_time_patterns_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_time_patterns_institution_id ON public.time_patterns USING btree (institution_id);


--
-- Name: ix_time_patterns_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_time_patterns_scope ON public.time_patterns USING btree (institution_id, scope_type, scope_id);


--
-- Name: ix_timetable_overrides_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_overrides_institution ON public.timetable_overrides USING btree (institution_id);


--
-- Name: ix_timetable_overrides_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_overrides_institution_id ON public.timetable_overrides USING btree (institution_id);


--
-- Name: ix_timetable_slots_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_course ON public.timetable_slots USING btree (course_code);


--
-- Name: ix_timetable_slots_faculty; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_faculty ON public.timetable_slots USING btree (faculty_id);


--
-- Name: ix_timetable_slots_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_institution ON public.timetable_slots USING btree (institution_id);


--
-- Name: ix_timetable_slots_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_institution_id ON public.timetable_slots USING btree (institution_id);


--
-- Name: ix_timetable_slots_lab_group; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_lab_group ON public.timetable_slots USING btree (lab_group_id);


--
-- Name: ix_timetable_slots_section_day; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_section_day ON public.timetable_slots USING btree (section_id, day_of_week);


--
-- Name: ix_timetable_slots_slot_definition; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_slots_slot_definition ON public.timetable_slots USING btree (slot_definition_id);


--
-- Name: ix_timetable_versions_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_versions_institution ON public.timetable_versions USING btree (institution_id);


--
-- Name: ix_timetable_versions_section; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_timetable_versions_section ON public.timetable_versions USING btree (section_id, status);


--
-- Name: ix_topic_completions_faculty_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_topic_completions_faculty_course ON public.topic_completions USING btree (faculty_id, course_code);


--
-- Name: ix_topic_completions_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_topic_completions_institution ON public.topic_completions USING btree (institution_id);


--
-- Name: ix_topic_completions_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_topic_completions_institution_id ON public.topic_completions USING btree (institution_id);


--
-- Name: ix_topic_completions_section_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_topic_completions_section_course ON public.topic_completions USING btree (section_id, course_code);


--
-- Name: ix_topic_completions_topic_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_topic_completions_topic_id ON public.topic_completions USING btree (topic_id);


--
-- Name: ix_user_campuses_campus_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_campuses_campus_id ON public.user_campuses USING btree (campus_id);


--
-- Name: ix_user_campuses_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_campuses_institution_id ON public.user_campuses USING btree (institution_id);


--
-- Name: ix_user_campuses_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_campuses_user_id ON public.user_campuses USING btree (user_id);


--
-- Name: ix_user_capability_overrides_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_capability_overrides_institution ON public.user_capability_overrides USING btree (institution_id);


--
-- Name: ix_user_capability_overrides_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_capability_overrides_institution_id ON public.user_capability_overrides USING btree (institution_id);


--
-- Name: ix_user_roles_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_roles_institution ON public.user_roles USING btree (institution_id, role_key);


--
-- Name: ix_user_roles_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_roles_institution_id ON public.user_roles USING btree (institution_id);


--
-- Name: ix_user_roles_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_roles_lookup ON public.user_roles USING btree (institution_id, user_id);


--
-- Name: ix_user_roles_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_roles_user ON public.user_roles USING btree (user_id);


--
-- Name: ix_users_active_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_active_role ON public.users USING btree (role) WHERE (deleted_at IS NULL);


--
-- Name: ix_users_department_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_department_role ON public.users USING btree (department_id, role);


--
-- Name: ix_users_institution; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_institution ON public.users USING btree (institution_id);


--
-- Name: ix_users_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_institution_id ON public.users USING btree (institution_id);


--
-- Name: ix_users_institution_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_institution_role ON public.users USING btree (institution_id, role);


--
-- Name: ix_users_permission_revoked; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_permission_revoked ON public.users USING btree (permission_revoked_at);


--
-- Name: ix_users_tenant_email; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_users_tenant_email ON public.users USING btree (institution_id, email);


--
-- Name: ix_wa_group_mapping_course_section; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_wa_group_mapping_course_section ON public.whatsapp_group_mappings USING btree (course_code, section_id);


--
-- Name: ix_webhook_deliveries_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_deliveries_created_at ON public.webhook_deliveries USING btree (created_at);


--
-- Name: ix_webhook_deliveries_endpoint_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_deliveries_endpoint_id ON public.webhook_deliveries USING btree (endpoint_id);


--
-- Name: ix_webhook_deliveries_event_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_deliveries_event_type ON public.webhook_deliveries USING btree (event_type);


--
-- Name: ix_webhook_deliveries_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_deliveries_institution_id ON public.webhook_deliveries USING btree (institution_id);


--
-- Name: ix_webhook_deliveries_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_deliveries_status ON public.webhook_deliveries USING btree (status);


--
-- Name: ix_webhook_endpoints_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_webhook_endpoints_institution_id ON public.webhook_endpoints USING btree (institution_id);


--
-- Name: ix_whatsapp_group_mappings_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_group_mappings_institution_id ON public.whatsapp_group_mappings USING btree (institution_id);


--
-- Name: ix_whatsapp_messages_campaign_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_campaign_id ON public.whatsapp_messages USING btree (campaign_id);


--
-- Name: ix_whatsapp_messages_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_event ON public.whatsapp_messages USING btree (event);


--
-- Name: ix_whatsapp_messages_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_institution_id ON public.whatsapp_messages USING btree (institution_id);


--
-- Name: ix_whatsapp_messages_phone; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_phone ON public.whatsapp_messages USING btree (phone);


--
-- Name: ix_whatsapp_messages_queued_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_queued_at ON public.whatsapp_messages USING btree (queued_at);


--
-- Name: ix_whatsapp_messages_recipient_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_recipient_user_id ON public.whatsapp_messages USING btree (recipient_user_id);


--
-- Name: ix_whatsapp_messages_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whatsapp_messages_status ON public.whatsapp_messages USING btree (status);


--
-- Name: ix_workflow_definitions_entity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_definitions_entity ON public.workflow_definitions USING btree (entity);


--
-- Name: ix_workflow_definitions_module_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_definitions_module_code ON public.workflow_definitions USING btree (module_code);


--
-- Name: ix_workflow_instances_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_created_at ON public.workflow_instances USING btree (created_at);


--
-- Name: ix_workflow_instances_due_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_due_at ON public.workflow_instances USING btree (due_at);


--
-- Name: ix_workflow_instances_entity_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_entity_id ON public.workflow_instances USING btree (entity_id);


--
-- Name: ix_workflow_instances_entity_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_entity_type ON public.workflow_instances USING btree (entity_type);


--
-- Name: ix_workflow_instances_institution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_institution_id ON public.workflow_instances USING btree (institution_id);


--
-- Name: ix_workflow_instances_state; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_state ON public.workflow_instances USING btree (state);


--
-- Name: ix_workflow_instances_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_instances_workflow_code ON public.workflow_instances USING btree (workflow_code);


--
-- Name: ix_workflow_transitions_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_transitions_action ON public.workflow_transitions USING btree (action);


--
-- Name: ix_workflow_transitions_from_state; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_transitions_from_state ON public.workflow_transitions USING btree (from_state);


--
-- Name: ix_workflow_transitions_workflow_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_transitions_workflow_code ON public.workflow_transitions USING btree (workflow_code);


--
-- Name: uq_admissions_application_no; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_admissions_application_no ON public.admissions USING btree (institution_id, application_no);


--
-- Name: uq_alumni_student; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_alumni_student ON public.alumni_records USING btree (institution_id, student_id);


--
-- Name: uq_calendar_days_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_calendar_days_scope ON public.calendar_days USING btree (institution_id, date, scope_type, scope_id) NULLS NOT DISTINCT;


--
-- Name: uq_calendar_sources_tenant_code; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_calendar_sources_tenant_code ON public.calendar_sources USING btree (institution_id, code);


--
-- Name: uq_domain_events_dedupe; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_domain_events_dedupe ON public.domain_events USING btree (institution_id, dedupe_key);


--
-- Name: uq_exit_clearances_kind; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_exit_clearances_kind ON public.exit_clearances USING btree (exit_request_id, kind);


--
-- Name: uq_fee_agreements_student_year_active; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_fee_agreements_student_year_active ON public.fee_agreements USING btree (institution_id, student_id, academic_year) WHERE ((status)::text = 'active'::text);


--
-- Name: uq_fee_structures_tenant_code_year_program; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_fee_structures_tenant_code_year_program ON public.fee_structures USING btree (institution_id, code, academic_year, programme_id) WHERE (is_active = true);


--
-- Name: uq_institution_domains_primary; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_institution_domains_primary ON public.institution_domains USING btree (institution_id) WHERE is_primary;


--
-- Name: uq_institution_function_override; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_institution_function_override ON public.institution_function_overrides USING btree (institution_id, client_code, function_code);


--
-- Name: uq_institution_settings_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_institution_settings_scope ON public.institution_settings USING btree (institution_id, scope_type, scope_id, key);


--
-- Name: uq_institutions_slug; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_institutions_slug ON public.institutions USING btree (slug);


--
-- Name: uq_org_assignment; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_org_assignment ON public.scope_assignments USING btree (institution_id, user_id, scope_node_id, bundle_id);


--
-- Name: uq_org_unit_code; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_org_unit_code ON public.scope_nodes USING btree (institution_id, code);


--
-- Name: uq_period_grids_default; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_period_grids_default ON public.period_grids USING btree (institution_id, scope_type, scope_id) NULLS NOT DISTINCT WHERE is_default;


--
-- Name: uq_periods_slot_def; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_periods_slot_def ON public.periods USING btree (slot_definition_id) WHERE (slot_definition_id IS NOT NULL);


--
-- Name: uq_report_column_defs; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_report_column_defs ON public.report_column_defs USING btree (report_code, column_key);


--
-- Name: uq_report_saved_views; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_report_saved_views ON public.report_saved_views USING btree (report_code, user_id, scope_type, scope_id, name);


--
-- Name: uq_role_bundle_code; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_role_bundle_code ON public.role_bundles USING btree (institution_id, code);


--
-- Name: uq_time_patterns_default; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_time_patterns_default ON public.time_patterns USING btree (institution_id, scope_type, scope_id) NULLS NOT DISTINCT WHERE is_default;


--
-- Name: academic_terms trg_academic_term_lifecycle; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_academic_term_lifecycle BEFORE DELETE OR UPDATE ON public.academic_terms FOR EACH ROW EXECUTE FUNCTION public.enforce_academic_term_lifecycle();


--
-- Name: attendance_records trg_attendance_records_summary; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_attendance_records_summary AFTER INSERT OR DELETE OR UPDATE ON public.attendance_records FOR EACH ROW EXECUTE FUNCTION public.trg_refresh_summary();


--
-- Name: fee_adjustments trg_financial_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_financial_immutable BEFORE DELETE OR UPDATE ON public.fee_adjustments FOR EACH ROW EXECUTE FUNCTION public.prevent_financial_mutation();


--
-- Name: fee_agreement_lines trg_financial_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_financial_immutable BEFORE DELETE OR UPDATE ON public.fee_agreement_lines FOR EACH ROW EXECUTE FUNCTION public.prevent_financial_mutation();


--
-- Name: fee_receipts trg_financial_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_financial_immutable BEFORE DELETE OR UPDATE ON public.fee_receipts FOR EACH ROW EXECUTE FUNCTION public.prevent_financial_mutation();


--
-- Name: fee_refunds trg_financial_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_financial_immutable BEFORE DELETE OR UPDATE ON public.fee_refunds FOR EACH ROW EXECUTE FUNCTION public.prevent_financial_mutation();


--
-- Name: platform_audit_events trg_platform_audit_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_platform_audit_immutable BEFORE DELETE OR UPDATE ON public.platform_audit_events FOR EACH ROW EXECUTE FUNCTION public.prevent_audit_mutation();


--
-- Name: tenant_handovers trg_tenant_handover_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_tenant_handover_immutable BEFORE DELETE OR UPDATE ON public.tenant_handovers FOR EACH ROW EXECUTE FUNCTION public.prevent_onboarding_mutation();


--
-- Name: tenant_onboarding_records trg_tenant_onboarding_record_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_tenant_onboarding_record_immutable BEFORE DELETE OR UPDATE ON public.tenant_onboarding_records FOR EACH ROW EXECUTE FUNCTION public.prevent_onboarding_mutation();


--
-- Name: academic_terms academic_terms_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.academic_terms
    ADD CONSTRAINT academic_terms_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: artifact_usage artifact_usage_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifact_usage
    ADD CONSTRAINT artifact_usage_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: artifacts artifacts_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: attendance_audit attendance_audit_attendance_record_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_audit
    ADD CONSTRAINT attendance_audit_attendance_record_id_fkey FOREIGN KEY (attendance_record_id) REFERENCES public.attendance_records(id) ON DELETE CASCADE;


--
-- Name: attendance_records attendance_records_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records
    ADD CONSTRAINT attendance_records_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.attendance_sessions(id) ON DELETE CASCADE;


--
-- Name: attendance_records attendance_records_student_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records
    ADD CONSTRAINT attendance_records_student_id_fkey FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: attendance_sessions attendance_sessions_course_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_course_code_fkey FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE RESTRICT;


--
-- Name: attendance_sessions attendance_sessions_faculty_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_faculty_id_fkey FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: attendance_sessions attendance_sessions_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: attendance_sessions attendance_sessions_room_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE SET NULL;


--
-- Name: attendance_sessions attendance_sessions_section_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_section_id_fkey FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: attendance_sessions attendance_sessions_slot_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT attendance_sessions_slot_id_fkey FOREIGN KEY (slot_id) REFERENCES public.timetable_slots(id) ON DELETE SET NULL;


--
-- Name: attendance_summary attendance_summary_course_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT attendance_summary_course_code_fkey FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE RESTRICT;


--
-- Name: attendance_summary attendance_summary_section_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT attendance_summary_section_id_fkey FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: attendance_summary attendance_summary_student_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT attendance_summary_student_id_fkey FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: audit_logs audit_logs_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE SET NULL;


--
-- Name: audit_logs audit_logs_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: board_commands board_commands_board_profile_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_commands
    ADD CONSTRAINT board_commands_board_profile_id_fkey FOREIGN KEY (board_profile_id) REFERENCES public.board_profiles(id) ON DELETE CASCADE;


--
-- Name: board_commands board_commands_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_commands
    ADD CONSTRAINT board_commands_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: configs configs_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.configs
    ADD CONSTRAINT configs_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: courses courses_department_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_department_id_fkey FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE RESTRICT;


--
-- Name: courses courses_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: departments departments_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.departments
    ADD CONSTRAINT departments_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: device_tokens device_tokens_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_tokens
    ADD CONSTRAINT device_tokens_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: device_tokens device_tokens_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_tokens
    ADD CONSTRAINT device_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: devices devices_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devices
    ADD CONSTRAINT devices_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: enrollments enrollments_course_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_course_code_fkey FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE RESTRICT;


--
-- Name: enrollments enrollments_section_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_section_id_fkey FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: enrollments enrollments_student_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_student_id_fkey FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: faculty_profiles faculty_profiles_department_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT faculty_profiles_department_id_fkey FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE RESTRICT;


--
-- Name: faculty_profiles faculty_profiles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT faculty_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: feature_flags feature_flags_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.feature_flags
    ADD CONSTRAINT feature_flags_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: admission_batches fk_admission_batches_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches
    ADD CONSTRAINT fk_admission_batches_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: admission_batches fk_admission_batches_program_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches
    ADD CONSTRAINT fk_admission_batches_program_id_programs FOREIGN KEY (program_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: admission_batches fk_admission_batches_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_batches
    ADD CONSTRAINT fk_admission_batches_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE SET NULL;


--
-- Name: admission_contacts fk_admission_contacts_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_contacts
    ADD CONSTRAINT fk_admission_contacts_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: admission_contacts fk_admission_contacts_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admission_contacts
    ADD CONSTRAINT fk_admission_contacts_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: admissions fk_admissions_batch; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_batch FOREIGN KEY (batch_id) REFERENCES public.admission_batches(id) ON DELETE SET NULL;


--
-- Name: admissions fk_admissions_campus; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_campus FOREIGN KEY (institution_id, campus_id) REFERENCES public.campuses(institution_id, id) ON DELETE RESTRICT;


--
-- Name: admissions fk_admissions_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: admissions fk_admissions_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_programme_id_programs FOREIGN KEY (programme_id) REFERENCES public.programs(id) ON DELETE RESTRICT;


--
-- Name: admissions fk_admissions_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: admissions fk_admissions_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admissions
    ADD CONSTRAINT fk_admissions_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: alumni_records fk_alumni_records_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alumni_records
    ADD CONSTRAINT fk_alumni_records_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: alumni_records fk_alumni_records_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alumni_records
    ADD CONSTRAINT fk_alumni_records_programme_id_programs FOREIGN KEY (programme_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: alumni_records fk_alumni_records_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alumni_records
    ADD CONSTRAINT fk_alumni_records_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: api_keys fk_api_keys_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: attendance_decisions fk_attendance_decisions_attendance_record_id_attendance_records; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_decisions
    ADD CONSTRAINT fk_attendance_decisions_attendance_record_id_attendance_records FOREIGN KEY (attendance_record_id) REFERENCES public.attendance_records(id) ON DELETE CASCADE;


--
-- Name: attendance_decisions fk_attendance_decisions_supersedes_decision_id_attendan_1d24; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_decisions
    ADD CONSTRAINT fk_attendance_decisions_supersedes_decision_id_attendan_1d24 FOREIGN KEY (supersedes_decision_id) REFERENCES public.attendance_decisions(id) ON DELETE SET NULL;


--
-- Name: attendance_records fk_attendance_records_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_records
    ADD CONSTRAINT fk_attendance_records_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: attendance_sessions fk_attendance_sessions_term; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_sessions
    ADD CONSTRAINT fk_attendance_sessions_term FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: attendance_summary fk_attendance_summary_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attendance_summary
    ADD CONSTRAINT fk_attendance_summary_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: authority_documents fk_authority_documents_declared_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT fk_authority_documents_declared_by_users FOREIGN KEY (declared_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: authority_documents fk_authority_documents_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT fk_authority_documents_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: authority_documents fk_authority_documents_supersedes_id_authority_documents; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.authority_documents
    ADD CONSTRAINT fk_authority_documents_supersedes_id_authority_documents FOREIGN KEY (supersedes_id) REFERENCES public.authority_documents(id) ON DELETE SET NULL;


--
-- Name: board_configs fk_board_configs_board_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_configs
    ADD CONSTRAINT fk_board_configs_board_id_users FOREIGN KEY (board_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: board_configs fk_board_configs_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_configs
    ADD CONSTRAINT fk_board_configs_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: board_drift_logs fk_board_drift_logs_board_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_drift_logs
    ADD CONSTRAINT fk_board_drift_logs_board_id_users FOREIGN KEY (board_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: board_drift_logs fk_board_drift_logs_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_drift_logs
    ADD CONSTRAINT fk_board_drift_logs_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: board_heartbeats fk_board_heartbeats_board_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_heartbeats
    ADD CONSTRAINT fk_board_heartbeats_board_id_users FOREIGN KEY (board_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: board_heartbeats fk_board_heartbeats_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_heartbeats
    ADD CONSTRAINT fk_board_heartbeats_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: board_profiles fk_board_profiles_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT fk_board_profiles_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: board_profiles fk_board_profiles_room_id_rooms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT fk_board_profiles_room_id_rooms FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE SET NULL;


--
-- Name: board_profiles fk_board_profiles_section_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT fk_board_profiles_section_id FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: board_profiles fk_board_profiles_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_profiles
    ADD CONSTRAINT fk_board_profiles_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: board_update_logs fk_board_update_logs_board_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_update_logs
    ADD CONSTRAINT fk_board_update_logs_board_id_users FOREIGN KEY (board_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: board_update_logs fk_board_update_logs_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.board_update_logs
    ADD CONSTRAINT fk_board_update_logs_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: bus_boardings fk_bus_boardings_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_boardings
    ADD CONSTRAINT fk_bus_boardings_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: bus_boardings fk_bus_boardings_trip_id_bus_trips; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_boardings
    ADD CONSTRAINT fk_bus_boardings_trip_id_bus_trips FOREIGN KEY (trip_id) REFERENCES public.bus_trips(id) ON DELETE CASCADE;


--
-- Name: bus_devices fk_bus_devices_active_trip; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_devices
    ADD CONSTRAINT fk_bus_devices_active_trip FOREIGN KEY (active_trip_id) REFERENCES public.bus_trips(id) ON DELETE SET NULL;


--
-- Name: bus_devices fk_bus_devices_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_devices
    ADD CONSTRAINT fk_bus_devices_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: bus_positions fk_bus_positions_device_id_bus_devices; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_positions
    ADD CONSTRAINT fk_bus_positions_device_id_bus_devices FOREIGN KEY (device_id) REFERENCES public.bus_devices(id) ON DELETE CASCADE;


--
-- Name: bus_positions fk_bus_positions_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_positions
    ADD CONSTRAINT fk_bus_positions_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: bus_positions fk_bus_positions_trip_id_bus_trips; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_positions
    ADD CONSTRAINT fk_bus_positions_trip_id_bus_trips FOREIGN KEY (trip_id) REFERENCES public.bus_trips(id) ON DELETE SET NULL;


--
-- Name: bus_tap_events fk_bus_tap_events_device_id_bus_devices; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_tap_events
    ADD CONSTRAINT fk_bus_tap_events_device_id_bus_devices FOREIGN KEY (device_id) REFERENCES public.bus_devices(id) ON DELETE CASCADE;


--
-- Name: bus_tap_events fk_bus_tap_events_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_tap_events
    ADD CONSTRAINT fk_bus_tap_events_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: bus_tap_events fk_bus_tap_events_trip_id_bus_trips; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_tap_events
    ADD CONSTRAINT fk_bus_tap_events_trip_id_bus_trips FOREIGN KEY (trip_id) REFERENCES public.bus_trips(id) ON DELETE CASCADE;


--
-- Name: bus_trips fk_bus_trips_device_id_bus_devices; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_trips
    ADD CONSTRAINT fk_bus_trips_device_id_bus_devices FOREIGN KEY (device_id) REFERENCES public.bus_devices(id) ON DELETE CASCADE;


--
-- Name: bus_trips fk_bus_trips_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bus_trips
    ADD CONSTRAINT fk_bus_trips_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: calendar_day_tasks fk_calendar_day_tasks_assignee_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_day_tasks
    ADD CONSTRAINT fk_calendar_day_tasks_assignee_id_users FOREIGN KEY (assignee_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: calendar_day_tasks fk_calendar_day_tasks_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_day_tasks
    ADD CONSTRAINT fk_calendar_day_tasks_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: calendar_day_tasks fk_calendar_day_tasks_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_day_tasks
    ADD CONSTRAINT fk_calendar_day_tasks_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: calendar_days fk_calendar_days_declared_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_days
    ADD CONSTRAINT fk_calendar_days_declared_by_users FOREIGN KEY (declared_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: calendar_days fk_calendar_days_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_days
    ADD CONSTRAINT fk_calendar_days_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: calendar_declarations fk_calendar_declarations_authority_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_declarations
    ADD CONSTRAINT fk_calendar_declarations_authority_id_users FOREIGN KEY (authority_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: calendar_declarations fk_calendar_declarations_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_declarations
    ADD CONSTRAINT fk_calendar_declarations_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: calendar_declarations fk_calendar_declarations_timetable_version; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_declarations
    ADD CONSTRAINT fk_calendar_declarations_timetable_version FOREIGN KEY (timetable_version_id) REFERENCES public.timetable_versions(id) ON DELETE SET NULL;


--
-- Name: calendar_sources fk_calendar_sources_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calendar_sources
    ADD CONSTRAINT fk_calendar_sources_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: campuses fk_campuses_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.campuses
    ADD CONSTRAINT fk_campuses_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: checklist_instances fk_checklist_instances_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_instances
    ADD CONSTRAINT fk_checklist_instances_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: checklist_items fk_checklist_items_instance_id_checklist_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_items
    ADD CONSTRAINT fk_checklist_items_instance_id_checklist_instances FOREIGN KEY (instance_id) REFERENCES public.checklist_instances(id) ON DELETE CASCADE;


--
-- Name: checklist_items fk_checklist_items_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_items
    ADD CONSTRAINT fk_checklist_items_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: checklist_templates fk_checklist_templates_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checklist_templates
    ADD CONSTRAINT fk_checklist_templates_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: course_outcomes fk_course_outcomes_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_outcomes
    ADD CONSTRAINT fk_course_outcomes_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE CASCADE;


--
-- Name: course_outcomes fk_course_outcomes_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_outcomes
    ADD CONSTRAINT fk_course_outcomes_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: course_outcomes fk_course_outcomes_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_outcomes
    ADD CONSTRAINT fk_course_outcomes_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE CASCADE;


--
-- Name: devices fk_devices_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devices
    ADD CONSTRAINT fk_devices_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: discipline_categories fk_discipline_categories_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_categories
    ADD CONSTRAINT fk_discipline_categories_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: discipline_records fk_discipline_records_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_records
    ADD CONSTRAINT fk_discipline_records_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: discipline_records fk_discipline_records_type_id_discipline_types; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_records
    ADD CONSTRAINT fk_discipline_records_type_id_discipline_types FOREIGN KEY (type_id) REFERENCES public.discipline_types(id) ON DELETE RESTRICT;


--
-- Name: discipline_types fk_discipline_types_category_id_discipline_categories; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_types
    ADD CONSTRAINT fk_discipline_types_category_id_discipline_categories FOREIGN KEY (category_id) REFERENCES public.discipline_categories(id) ON DELETE CASCADE;


--
-- Name: discipline_types fk_discipline_types_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.discipline_types
    ADD CONSTRAINT fk_discipline_types_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: dnd_registry fk_dnd_registry_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.dnd_registry
    ADD CONSTRAINT fk_dnd_registry_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: document_series fk_document_series_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_series
    ADD CONSTRAINT fk_document_series_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: domain_events fk_domain_events_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.domain_events
    ADD CONSTRAINT fk_domain_events_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: enrollments fk_enrollments_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT fk_enrollments_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: enrollments fk_enrollments_term; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT fk_enrollments_term FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: exam_cycles fk_exam_cycles_exam_type_id_exam_types; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_exam_type_id_exam_types FOREIGN KEY (exam_type_id) REFERENCES public.exam_types(id) ON DELETE RESTRICT;


--
-- Name: exam_cycles fk_exam_cycles_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_cycles fk_exam_cycles_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_programme_id_programs FOREIGN KEY (programme_id) REFERENCES public.programs(id) ON DELETE RESTRICT;


--
-- Name: exam_cycles fk_exam_cycles_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: exam_cycles fk_exam_cycles_term_id_academic_terms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_term_id_academic_terms FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: exam_cycles fk_exam_cycles_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_cycles
    ADD CONSTRAINT fk_exam_cycles_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: exam_marks fk_exam_marks_exam_cycle_id_exam_cycles; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT fk_exam_marks_exam_cycle_id_exam_cycles FOREIGN KEY (exam_cycle_id) REFERENCES public.exam_cycles(id) ON DELETE CASCADE;


--
-- Name: exam_marks fk_exam_marks_exam_subject_id_exam_subjects; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT fk_exam_marks_exam_subject_id_exam_subjects FOREIGN KEY (exam_subject_id) REFERENCES public.exam_subjects(id) ON DELETE CASCADE;


--
-- Name: exam_marks fk_exam_marks_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT fk_exam_marks_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_marks fk_exam_marks_registration_id_exam_registrations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_marks
    ADD CONSTRAINT fk_exam_marks_registration_id_exam_registrations FOREIGN KEY (registration_id) REFERENCES public.exam_registrations(id) ON DELETE CASCADE;


--
-- Name: exam_registrations fk_exam_registrations_exam_cycle_id_exam_cycles; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_registrations
    ADD CONSTRAINT fk_exam_registrations_exam_cycle_id_exam_cycles FOREIGN KEY (exam_cycle_id) REFERENCES public.exam_cycles(id) ON DELETE CASCADE;


--
-- Name: exam_registrations fk_exam_registrations_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_registrations
    ADD CONSTRAINT fk_exam_registrations_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_seating fk_exam_seating_exam_cycle_id_exam_cycles; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT fk_exam_seating_exam_cycle_id_exam_cycles FOREIGN KEY (exam_cycle_id) REFERENCES public.exam_cycles(id) ON DELETE CASCADE;


--
-- Name: exam_seating fk_exam_seating_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT fk_exam_seating_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_seating fk_exam_seating_registration_id_exam_registrations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT fk_exam_seating_registration_id_exam_registrations FOREIGN KEY (registration_id) REFERENCES public.exam_registrations(id) ON DELETE CASCADE;


--
-- Name: exam_seating fk_exam_seating_room_id_rooms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_seating
    ADD CONSTRAINT fk_exam_seating_room_id_rooms FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE RESTRICT;


--
-- Name: exam_series fk_exam_series_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: exam_series fk_exam_series_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_series fk_exam_series_program_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_program_id_programs FOREIGN KEY (program_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: exam_series fk_exam_series_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE SET NULL;


--
-- Name: exam_series fk_exam_series_source_document; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_source_document FOREIGN KEY (source_document_id) REFERENCES public.authority_documents(id) ON DELETE SET NULL;


--
-- Name: exam_series fk_exam_series_term_id_academic_terms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_series
    ADD CONSTRAINT fk_exam_series_term_id_academic_terms FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE RESTRICT;


--
-- Name: exam_sessions fk_exam_sessions_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: exam_sessions fk_exam_sessions_declaration_id_calendar_declarations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_declaration_id_calendar_declarations FOREIGN KEY (declaration_id) REFERENCES public.calendar_declarations(id) ON DELETE SET NULL;


--
-- Name: exam_sessions fk_exam_sessions_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_sessions fk_exam_sessions_room_id_rooms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_room_id_rooms FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE SET NULL;


--
-- Name: exam_sessions fk_exam_sessions_section; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_section FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: exam_sessions fk_exam_sessions_series; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_sessions
    ADD CONSTRAINT fk_exam_sessions_series FOREIGN KEY (exam_series_id) REFERENCES public.exam_series(id) ON DELETE SET NULL;


--
-- Name: exam_subjects fk_exam_subjects_exam_cycle_id_exam_cycles; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_subjects
    ADD CONSTRAINT fk_exam_subjects_exam_cycle_id_exam_cycles FOREIGN KEY (exam_cycle_id) REFERENCES public.exam_cycles(id) ON DELETE CASCADE;


--
-- Name: exam_subjects fk_exam_subjects_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_subjects
    ADD CONSTRAINT fk_exam_subjects_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exam_types fk_exam_types_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exam_types
    ADD CONSTRAINT fk_exam_types_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exit_clearances fk_exit_clearances_exit_request_id_exit_requests; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_clearances
    ADD CONSTRAINT fk_exit_clearances_exit_request_id_exit_requests FOREIGN KEY (exit_request_id) REFERENCES public.exit_requests(id) ON DELETE CASCADE;


--
-- Name: exit_clearances fk_exit_clearances_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_clearances
    ADD CONSTRAINT fk_exit_clearances_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exit_documents fk_exit_documents_exit_request_id_exit_requests; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_documents
    ADD CONSTRAINT fk_exit_documents_exit_request_id_exit_requests FOREIGN KEY (exit_request_id) REFERENCES public.exit_requests(id) ON DELETE CASCADE;


--
-- Name: exit_documents fk_exit_documents_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_documents
    ADD CONSTRAINT fk_exit_documents_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exit_requests fk_exit_requests_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_requests
    ADD CONSTRAINT fk_exit_requests_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: exit_requests fk_exit_requests_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.exit_requests
    ADD CONSTRAINT fk_exit_requests_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: faculty_allocations fk_faculty_allocations_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE RESTRICT;


--
-- Name: faculty_allocations fk_faculty_allocations_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: faculty_allocations fk_faculty_allocations_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: faculty_allocations fk_faculty_allocations_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE RESTRICT;


--
-- Name: faculty_allocations fk_faculty_allocations_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE RESTRICT;


--
-- Name: faculty_allocations fk_faculty_allocations_term; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_allocations
    ADD CONSTRAINT fk_faculty_allocations_term FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: faculty_period_alerts fk_faculty_period_alerts_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_period_alerts
    ADD CONSTRAINT fk_faculty_period_alerts_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id);


--
-- Name: faculty_period_alerts fk_faculty_period_alerts_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_period_alerts
    ADD CONSTRAINT fk_faculty_period_alerts_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: faculty_period_alerts fk_faculty_period_alerts_timetable_slot_id_timetable_slots; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_period_alerts
    ADD CONSTRAINT fk_faculty_period_alerts_timetable_slot_id_timetable_slots FOREIGN KEY (timetable_slot_id) REFERENCES public.timetable_slots(id);


--
-- Name: faculty_pins fk_faculty_pins_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_pins
    ADD CONSTRAINT fk_faculty_pins_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: faculty_pins fk_faculty_pins_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_pins
    ADD CONSTRAINT fk_faculty_pins_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: faculty_profiles fk_faculty_profiles_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.faculty_profiles
    ADD CONSTRAINT fk_faculty_profiles_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_adjustments fk_fee_adjustments_agreement_id_fee_agreements; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_adjustments
    ADD CONSTRAINT fk_fee_adjustments_agreement_id_fee_agreements FOREIGN KEY (agreement_id) REFERENCES public.fee_agreements(id) ON DELETE SET NULL;


--
-- Name: fee_adjustments fk_fee_adjustments_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_adjustments
    ADD CONSTRAINT fk_fee_adjustments_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_adjustments fk_fee_adjustments_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_adjustments
    ADD CONSTRAINT fk_fee_adjustments_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_agreement_lines fk_fee_agreement_lines_agreement_id_fee_agreements; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreement_lines
    ADD CONSTRAINT fk_fee_agreement_lines_agreement_id_fee_agreements FOREIGN KEY (agreement_id) REFERENCES public.fee_agreements(id) ON DELETE CASCADE;


--
-- Name: fee_agreement_lines fk_fee_agreement_lines_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreement_lines
    ADD CONSTRAINT fk_fee_agreement_lines_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_agreement_lines fk_fee_agreement_lines_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreement_lines
    ADD CONSTRAINT fk_fee_agreement_lines_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_agreements fk_fee_agreements_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreements
    ADD CONSTRAINT fk_fee_agreements_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_agreements fk_fee_agreements_structure_id_fee_structures; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_agreements
    ADD CONSTRAINT fk_fee_agreements_structure_id_fee_structures FOREIGN KEY (structure_id) REFERENCES public.fee_structures(id) ON DELETE SET NULL;


--
-- Name: fee_firms fk_fee_firms_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_firms
    ADD CONSTRAINT fk_fee_firms_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_heads fk_fee_heads_firm_id_fee_firms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_heads
    ADD CONSTRAINT fk_fee_heads_firm_id_fee_firms FOREIGN KEY (firm_id) REFERENCES public.fee_firms(id) ON DELETE CASCADE;


--
-- Name: fee_heads fk_fee_heads_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_heads
    ADD CONSTRAINT fk_fee_heads_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_instalments fk_fee_instalments_agreement_id_fee_agreements; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_instalments
    ADD CONSTRAINT fk_fee_instalments_agreement_id_fee_agreements FOREIGN KEY (agreement_id) REFERENCES public.fee_agreements(id) ON DELETE CASCADE;


--
-- Name: fee_instalments fk_fee_instalments_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_instalments
    ADD CONSTRAINT fk_fee_instalments_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_instalments fk_fee_instalments_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_instalments
    ADD CONSTRAINT fk_fee_instalments_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_receipts fk_fee_receipts_agreement_id_fee_agreements; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT fk_fee_receipts_agreement_id_fee_agreements FOREIGN KEY (agreement_id) REFERENCES public.fee_agreements(id) ON DELETE SET NULL;


--
-- Name: fee_receipts fk_fee_receipts_campus; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT fk_fee_receipts_campus FOREIGN KEY (institution_id, campus_id) REFERENCES public.campuses(institution_id, id) ON DELETE RESTRICT;


--
-- Name: fee_receipts fk_fee_receipts_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT fk_fee_receipts_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_receipts fk_fee_receipts_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_receipts
    ADD CONSTRAINT fk_fee_receipts_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_refunds fk_fee_refunds_agreement_id_fee_agreements; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT fk_fee_refunds_agreement_id_fee_agreements FOREIGN KEY (agreement_id) REFERENCES public.fee_agreements(id) ON DELETE SET NULL;


--
-- Name: fee_refunds fk_fee_refunds_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT fk_fee_refunds_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_refunds fk_fee_refunds_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT fk_fee_refunds_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_refunds fk_fee_refunds_receipt_id_fee_receipts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT fk_fee_refunds_receipt_id_fee_receipts FOREIGN KEY (receipt_id) REFERENCES public.fee_receipts(id) ON DELETE SET NULL;


--
-- Name: fee_refunds fk_fee_refunds_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_refunds
    ADD CONSTRAINT fk_fee_refunds_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: fee_structure_lines fk_fee_structure_lines_head_id_fee_heads; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structure_lines
    ADD CONSTRAINT fk_fee_structure_lines_head_id_fee_heads FOREIGN KEY (head_id) REFERENCES public.fee_heads(id) ON DELETE RESTRICT;


--
-- Name: fee_structure_lines fk_fee_structure_lines_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structure_lines
    ADD CONSTRAINT fk_fee_structure_lines_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_structure_lines fk_fee_structure_lines_structure_id_fee_structures; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structure_lines
    ADD CONSTRAINT fk_fee_structure_lines_structure_id_fee_structures FOREIGN KEY (structure_id) REFERENCES public.fee_structures(id) ON DELETE CASCADE;


--
-- Name: fee_structures fk_fee_structures_campus; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structures
    ADD CONSTRAINT fk_fee_structures_campus FOREIGN KEY (institution_id, campus_id) REFERENCES public.campuses(institution_id, id) ON DELETE RESTRICT;


--
-- Name: fee_structures fk_fee_structures_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structures
    ADD CONSTRAINT fk_fee_structures_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: fee_structures fk_fee_structures_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structures
    ADD CONSTRAINT fk_fee_structures_programme_id_programs FOREIGN KEY (programme_id) REFERENCES public.programs(id) ON DELETE RESTRICT;


--
-- Name: fee_structures fk_fee_structures_superseded_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fee_structures
    ADD CONSTRAINT fk_fee_structures_superseded_by FOREIGN KEY (superseded_by_id) REFERENCES public.fee_structures(id) ON DELETE SET NULL;


--
-- Name: grade_bands fk_grade_bands_grade_scale_id_grade_scales; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_bands
    ADD CONSTRAINT fk_grade_bands_grade_scale_id_grade_scales FOREIGN KEY (grade_scale_id) REFERENCES public.grade_scales(id) ON DELETE CASCADE;


--
-- Name: grade_bands fk_grade_bands_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_bands
    ADD CONSTRAINT fk_grade_bands_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: grade_scales fk_grade_scales_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_scales
    ADD CONSTRAINT fk_grade_scales_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_clients fk_institution_clients_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_clients
    ADD CONSTRAINT fk_institution_clients_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_modules fk_institution_modules_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_modules
    ADD CONSTRAINT fk_institution_modules_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_role_permissions fk_institution_role_permissions_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_role_permissions
    ADD CONSTRAINT fk_institution_role_permissions_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_roles fk_institution_roles_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_roles
    ADD CONSTRAINT fk_institution_roles_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_settings fk_institution_settings_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_settings
    ADD CONSTRAINT fk_institution_settings_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_user_group_members fk_institution_user_group_members_group_id_institution__60b6; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_members
    ADD CONSTRAINT fk_institution_user_group_members_group_id_institution__60b6 FOREIGN KEY (group_id) REFERENCES public.institution_user_groups(id) ON DELETE CASCADE;


--
-- Name: institution_user_group_members fk_institution_user_group_members_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_members
    ADD CONSTRAINT fk_institution_user_group_members_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_user_group_members fk_institution_user_group_members_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_members
    ADD CONSTRAINT fk_institution_user_group_members_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: institution_user_group_roles fk_institution_user_group_roles_group_id_institution_us_42af; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_roles
    ADD CONSTRAINT fk_institution_user_group_roles_group_id_institution_us_42af FOREIGN KEY (group_id) REFERENCES public.institution_user_groups(id) ON DELETE CASCADE;


--
-- Name: institution_user_group_roles fk_institution_user_group_roles_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_group_roles
    ADD CONSTRAINT fk_institution_user_group_roles_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_user_groups fk_institution_user_groups_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_user_groups
    ADD CONSTRAINT fk_institution_user_groups_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: lab_experiments fk_lab_experiments_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_experiments
    ADD CONSTRAINT fk_lab_experiments_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE CASCADE;


--
-- Name: lab_experiments fk_lab_experiments_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_experiments
    ADD CONSTRAINT fk_lab_experiments_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: lab_experiments fk_lab_experiments_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_experiments
    ADD CONSTRAINT fk_lab_experiments_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE CASCADE;


--
-- Name: leave_requests fk_leave_requests_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.leave_requests
    ADD CONSTRAINT fk_leave_requests_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: media_push_sessions fk_media_push_sessions_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.media_push_sessions
    ADD CONSTRAINT fk_media_push_sessions_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: notification_channels fk_notification_channels_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_channels
    ADD CONSTRAINT fk_notification_channels_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: platform_audit_events fk_platform_audit_events_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.platform_audit_events
    ADD CONSTRAINT fk_platform_audit_events_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE SET NULL;


--
-- Name: programs fk_programs_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.programs
    ADD CONSTRAINT fk_programs_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: regulations fk_regulations_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.regulations
    ADD CONSTRAINT fk_regulations_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: report_column_defs fk_report_column_defs_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_column_defs
    ADD CONSTRAINT fk_report_column_defs_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: report_column_defs fk_report_column_defs_report_code_report_definitions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_column_defs
    ADD CONSTRAINT fk_report_column_defs_report_code_report_definitions FOREIGN KEY (report_code) REFERENCES public.report_definitions(code) ON DELETE CASCADE;


--
-- Name: report_definitions fk_report_definitions_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_definitions
    ADD CONSTRAINT fk_report_definitions_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: report_saved_views fk_report_saved_views_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_saved_views
    ADD CONSTRAINT fk_report_saved_views_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: report_saved_views fk_report_saved_views_report_code_report_definitions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_saved_views
    ADD CONSTRAINT fk_report_saved_views_report_code_report_definitions FOREIGN KEY (report_code) REFERENCES public.report_definitions(code) ON DELETE CASCADE;


--
-- Name: report_templates fk_report_templates_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_templates
    ADD CONSTRAINT fk_report_templates_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: report_templates fk_report_templates_report_code_report_definitions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.report_templates
    ADD CONSTRAINT fk_report_templates_report_code_report_definitions FOREIGN KEY (report_code) REFERENCES public.report_definitions(code) ON DELETE CASCADE;


--
-- Name: resources fk_resources_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.resources
    ADD CONSTRAINT fk_resources_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: resources fk_resources_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.resources
    ADD CONSTRAINT fk_resources_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: resources fk_resources_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.resources
    ADD CONSTRAINT fk_resources_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: role_capabilities fk_role_capabilities_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_capabilities
    ADD CONSTRAINT fk_role_capabilities_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: role_capability_overrides fk_role_capability_overrides_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_capability_overrides
    ADD CONSTRAINT fk_role_capability_overrides_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: rooms fk_rooms_campus; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rooms
    ADD CONSTRAINT fk_rooms_campus FOREIGN KEY (institution_id, campus_id) REFERENCES public.campuses(institution_id, id) ON DELETE RESTRICT;


--
-- Name: rooms fk_rooms_department_id_departments; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rooms
    ADD CONSTRAINT fk_rooms_department_id_departments FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE SET NULL;


--
-- Name: sections fk_sections_batch; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sections
    ADD CONSTRAINT fk_sections_batch FOREIGN KEY (batch_id) REFERENCES public.admission_batches(id) ON DELETE SET NULL;


--
-- Name: sections fk_sections_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sections
    ADD CONSTRAINT fk_sections_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: sections fk_sections_term; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sections
    ADD CONSTRAINT fk_sections_term FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: session_attendees fk_session_attendees_session_id_attendance_sessions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.session_attendees
    ADD CONSTRAINT fk_session_attendees_session_id_attendance_sessions FOREIGN KEY (session_id) REFERENCES public.attendance_sessions(id) ON DELETE CASCADE;


--
-- Name: session_attendees fk_session_attendees_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.session_attendees
    ADD CONSTRAINT fk_session_attendees_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sms_messages fk_sms_messages_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sms_messages
    ADD CONSTRAINT fk_sms_messages_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: stored_notifications fk_stored_notifications_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stored_notifications
    ADD CONSTRAINT fk_stored_notifications_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_additional_info fk_student_additional_info_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_additional_info
    ADD CONSTRAINT fk_student_additional_info_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_additional_info fk_student_additional_info_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_additional_info
    ADD CONSTRAINT fk_student_additional_info_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_additional_info fk_student_additional_info_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_additional_info
    ADD CONSTRAINT fk_student_additional_info_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_addresses fk_student_addresses_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_addresses
    ADD CONSTRAINT fk_student_addresses_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_addresses fk_student_addresses_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_addresses
    ADD CONSTRAINT fk_student_addresses_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_addresses fk_student_addresses_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_addresses
    ADD CONSTRAINT fk_student_addresses_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_documents fk_student_documents_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_documents
    ADD CONSTRAINT fk_student_documents_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_documents fk_student_documents_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_documents
    ADD CONSTRAINT fk_student_documents_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_documents fk_student_documents_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_documents
    ADD CONSTRAINT fk_student_documents_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_family_photos fk_student_family_photos_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_family_photos
    ADD CONSTRAINT fk_student_family_photos_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_family_photos fk_student_family_photos_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_family_photos
    ADD CONSTRAINT fk_student_family_photos_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_family_photos fk_student_family_photos_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_family_photos
    ADD CONSTRAINT fk_student_family_photos_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_guardians fk_student_guardians_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_guardians
    ADD CONSTRAINT fk_student_guardians_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_guardians fk_student_guardians_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_guardians
    ADD CONSTRAINT fk_student_guardians_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_guardians fk_student_guardians_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_guardians
    ADD CONSTRAINT fk_student_guardians_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_illness_records fk_student_illness_records_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_illness_records
    ADD CONSTRAINT fk_student_illness_records_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_illness_records fk_student_illness_records_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_illness_records
    ADD CONSTRAINT fk_student_illness_records_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_illness_records fk_student_illness_records_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_illness_records
    ADD CONSTRAINT fk_student_illness_records_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_medical_notes fk_student_medical_notes_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_notes
    ADD CONSTRAINT fk_student_medical_notes_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_medical_notes fk_student_medical_notes_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_notes
    ADD CONSTRAINT fk_student_medical_notes_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_medical_notes fk_student_medical_notes_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_notes
    ADD CONSTRAINT fk_student_medical_notes_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_medical_observations fk_student_medical_observations_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_observations
    ADD CONSTRAINT fk_student_medical_observations_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_medical_observations fk_student_medical_observations_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_observations
    ADD CONSTRAINT fk_student_medical_observations_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_medical_observations fk_student_medical_observations_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_medical_observations
    ADD CONSTRAINT fk_student_medical_observations_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_notes fk_student_notes_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_notes
    ADD CONSTRAINT fk_student_notes_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_notes fk_student_notes_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_notes
    ADD CONSTRAINT fk_student_notes_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_notes fk_student_notes_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_notes
    ADD CONSTRAINT fk_student_notes_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_office_flags fk_student_office_flags_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_flags
    ADD CONSTRAINT fk_student_office_flags_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_office_flags fk_student_office_flags_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_flags
    ADD CONSTRAINT fk_student_office_flags_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_office_flags fk_student_office_flags_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_flags
    ADD CONSTRAINT fk_student_office_flags_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_office_use fk_student_office_use_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_use
    ADD CONSTRAINT fk_student_office_use_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_office_use fk_student_office_use_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_use
    ADD CONSTRAINT fk_student_office_use_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_office_use fk_student_office_use_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_office_use
    ADD CONSTRAINT fk_student_office_use_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_profiles fk_student_profiles_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT fk_student_profiles_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_promotions fk_student_promotions_from_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_from_programme_id_programs FOREIGN KEY (from_programme_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: student_promotions fk_student_promotions_from_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_from_section_id_sections FOREIGN KEY (from_section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: student_promotions fk_student_promotions_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_promotions fk_student_promotions_to_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_to_programme_id_programs FOREIGN KEY (to_programme_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: student_promotions fk_student_promotions_to_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_to_section_id_sections FOREIGN KEY (to_section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: student_promotions fk_student_promotions_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_promotions
    ADD CONSTRAINT fk_student_promotions_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: student_siblings fk_student_siblings_admission_id_admissions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_siblings
    ADD CONSTRAINT fk_student_siblings_admission_id_admissions FOREIGN KEY (admission_id) REFERENCES public.admissions(id) ON DELETE CASCADE;


--
-- Name: student_siblings fk_student_siblings_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_siblings
    ADD CONSTRAINT fk_student_siblings_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_siblings fk_student_siblings_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_siblings
    ADD CONSTRAINT fk_student_siblings_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: student_topic_bookmarks fk_student_topic_bookmarks_student_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_topic_bookmarks
    ADD CONSTRAINT fk_student_topic_bookmarks_student_id_users FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: student_topic_bookmarks fk_student_topic_bookmarks_topic_id_syllabus_topics; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_topic_bookmarks
    ADD CONSTRAINT fk_student_topic_bookmarks_topic_id_syllabus_topics FOREIGN KEY (topic_id) REFERENCES public.syllabus_topics(id) ON DELETE CASCADE;


--
-- Name: student_transfers fk_student_transfers_from_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_from_programme_id_programs FOREIGN KEY (from_programme_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: student_transfers fk_student_transfers_from_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_from_section_id_sections FOREIGN KEY (from_section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: student_transfers fk_student_transfers_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_transfers fk_student_transfers_to_programme_id_programs; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_to_programme_id_programs FOREIGN KEY (to_programme_id) REFERENCES public.programs(id) ON DELETE SET NULL;


--
-- Name: student_transfers fk_student_transfers_to_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_to_section_id_sections FOREIGN KEY (to_section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: student_transfers fk_student_transfers_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_transfers
    ADD CONSTRAINT fk_student_transfers_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: student_withdrawals fk_student_withdrawals_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_withdrawals
    ADD CONSTRAINT fk_student_withdrawals_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: student_withdrawals fk_student_withdrawals_workflow_instance_id_workflow_instances; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_withdrawals
    ADD CONSTRAINT fk_student_withdrawals_workflow_instance_id_workflow_instances FOREIGN KEY (workflow_instance_id) REFERENCES public.workflow_instances(id) ON DELETE SET NULL;


--
-- Name: subject_syllabi fk_subject_syllabi_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_syllabi
    ADD CONSTRAINT fk_subject_syllabi_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE CASCADE;


--
-- Name: subject_syllabi fk_subject_syllabi_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_syllabi
    ADD CONSTRAINT fk_subject_syllabi_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: subject_syllabi fk_subject_syllabi_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_syllabi
    ADD CONSTRAINT fk_subject_syllabi_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE CASCADE;


--
-- Name: subject_textbooks fk_subject_textbooks_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_textbooks
    ADD CONSTRAINT fk_subject_textbooks_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE CASCADE;


--
-- Name: subject_textbooks fk_subject_textbooks_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_textbooks
    ADD CONSTRAINT fk_subject_textbooks_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: subject_textbooks fk_subject_textbooks_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.subject_textbooks
    ADD CONSTRAINT fk_subject_textbooks_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE CASCADE;


--
-- Name: syllabus_topics fk_syllabus_topics_syllabus_unit_id_syllabus_units; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_topics
    ADD CONSTRAINT fk_syllabus_topics_syllabus_unit_id_syllabus_units FOREIGN KEY (syllabus_unit_id) REFERENCES public.syllabus_units(id) ON DELETE CASCADE;


--
-- Name: syllabus_units fk_syllabus_units_course_code_courses; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_units
    ADD CONSTRAINT fk_syllabus_units_course_code_courses FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE CASCADE;


--
-- Name: syllabus_units fk_syllabus_units_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_units
    ADD CONSTRAINT fk_syllabus_units_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: syllabus_units fk_syllabus_units_regulation_id_regulations; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.syllabus_units
    ADD CONSTRAINT fk_syllabus_units_regulation_id_regulations FOREIGN KEY (regulation_id) REFERENCES public.regulations(id) ON DELETE CASCADE;


--
-- Name: tenant_api_tokens fk_tenant_api_tokens_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_api_tokens
    ADD CONSTRAINT fk_tenant_api_tokens_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: tenant_audit_events fk_tenant_audit_events_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_audit_events
    ADD CONSTRAINT fk_tenant_audit_events_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: tenant_handovers fk_tenant_handover_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_handovers
    ADD CONSTRAINT fk_tenant_handover_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: tenant_handovers fk_tenant_handover_onboarding_record; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_handovers
    ADD CONSTRAINT fk_tenant_handover_onboarding_record FOREIGN KEY (onboarding_record_id) REFERENCES public.tenant_onboarding_records(id) ON DELETE RESTRICT;


--
-- Name: tenant_onboarding_records fk_tenant_onboarding_record_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_onboarding_records
    ADD CONSTRAINT fk_tenant_onboarding_record_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: tenant_onboarding_records fk_tenant_onboarding_record_supersedes; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_onboarding_records
    ADD CONSTRAINT fk_tenant_onboarding_record_supersedes FOREIGN KEY (supersedes_id) REFERENCES public.tenant_onboarding_records(id) ON DELETE RESTRICT;


--
-- Name: tenant_setup_drafts fk_tenant_setup_drafts_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_setup_drafts
    ADD CONSTRAINT fk_tenant_setup_drafts_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: timetable_overrides fk_timetable_overrides_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides
    ADD CONSTRAINT fk_timetable_overrides_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: timetable_overrides fk_timetable_overrides_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides
    ADD CONSTRAINT fk_timetable_overrides_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: timetable_overrides fk_timetable_overrides_room_id_rooms; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides
    ADD CONSTRAINT fk_timetable_overrides_room_id_rooms FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE SET NULL;


--
-- Name: timetable_overrides fk_timetable_overrides_slot_id_timetable_slots; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_overrides
    ADD CONSTRAINT fk_timetable_overrides_slot_id_timetable_slots FOREIGN KEY (slot_id) REFERENCES public.timetable_slots(id) ON DELETE CASCADE;


--
-- Name: timetable_slots fk_timetable_slots_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT fk_timetable_slots_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: timetable_slots fk_timetable_slots_slot_definition; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT fk_timetable_slots_slot_definition FOREIGN KEY (slot_definition_id) REFERENCES public.slot_definitions(id) ON DELETE SET NULL;


--
-- Name: timetable_versions fk_timetable_versions_created_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_created_by FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: timetable_versions fk_timetable_versions_grid; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_grid FOREIGN KEY (grid_id) REFERENCES public.period_grids(id) ON DELETE SET NULL;


--
-- Name: timetable_versions fk_timetable_versions_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: timetable_versions fk_timetable_versions_published_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_published_by FOREIGN KEY (published_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: timetable_versions fk_timetable_versions_section; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_section FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE CASCADE;


--
-- Name: timetable_versions fk_timetable_versions_source; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_source FOREIGN KEY (source_version_id) REFERENCES public.timetable_versions(id) ON DELETE SET NULL;


--
-- Name: timetable_versions fk_timetable_versions_term; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_versions
    ADD CONSTRAINT fk_timetable_versions_term FOREIGN KEY (term_id) REFERENCES public.academic_terms(id) ON DELETE SET NULL;


--
-- Name: topic_completions fk_topic_completions_faculty_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT fk_topic_completions_faculty_id_users FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: topic_completions fk_topic_completions_institution; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT fk_topic_completions_institution FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: topic_completions fk_topic_completions_section_id_sections; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT fk_topic_completions_section_id_sections FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE CASCADE;


--
-- Name: topic_completions fk_topic_completions_syllabus_unit_id_syllabus_units; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT fk_topic_completions_syllabus_unit_id_syllabus_units FOREIGN KEY (syllabus_unit_id) REFERENCES public.syllabus_units(id) ON DELETE CASCADE;


--
-- Name: topic_completions fk_topic_completions_topic_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.topic_completions
    ADD CONSTRAINT fk_topic_completions_topic_id FOREIGN KEY (topic_id) REFERENCES public.syllabus_topics(id) ON DELETE CASCADE;


--
-- Name: user_campuses fk_user_campuses_campus; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_campuses
    ADD CONSTRAINT fk_user_campuses_campus FOREIGN KEY (institution_id, campus_id) REFERENCES public.campuses(institution_id, id) ON DELETE RESTRICT;


--
-- Name: user_campuses fk_user_campuses_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_campuses
    ADD CONSTRAINT fk_user_campuses_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: user_campuses fk_user_campuses_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_campuses
    ADD CONSTRAINT fk_user_campuses_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_capability_overrides fk_user_capability_overrides_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_capability_overrides
    ADD CONSTRAINT fk_user_capability_overrides_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: user_capability_overrides fk_user_capability_overrides_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_capability_overrides
    ADD CONSTRAINT fk_user_capability_overrides_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_roles fk_user_roles_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT fk_user_roles_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: user_roles fk_user_roles_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT fk_user_roles_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: users fk_users_department_id_departments; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_department_id_departments FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE SET NULL;


--
-- Name: webhook_deliveries fk_webhook_deliveries_endpoint_id_webhook_endpoints; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT fk_webhook_deliveries_endpoint_id_webhook_endpoints FOREIGN KEY (endpoint_id) REFERENCES public.webhook_endpoints(id) ON DELETE CASCADE;


--
-- Name: webhook_deliveries fk_webhook_deliveries_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT fk_webhook_deliveries_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: webhook_endpoints fk_webhook_endpoints_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.webhook_endpoints
    ADD CONSTRAINT fk_webhook_endpoints_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: workflow_instances fk_workflow_instances_institution_id_institutions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_instances
    ADD CONSTRAINT fk_workflow_instances_institution_id_institutions FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: workflow_instances fk_workflow_instances_workflow_code_workflow_definitions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_instances
    ADD CONSTRAINT fk_workflow_instances_workflow_code_workflow_definitions FOREIGN KEY (workflow_code) REFERENCES public.workflow_definitions(id) ON DELETE RESTRICT;


--
-- Name: workflow_transitions fk_workflow_transitions_workflow_code_workflow_definitions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_transitions
    ADD CONSTRAINT fk_workflow_transitions_workflow_code_workflow_definitions FOREIGN KEY (workflow_code) REFERENCES public.workflow_definitions(id) ON DELETE CASCADE;


--
-- Name: idempotency_keys idempotency_keys_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.idempotency_keys
    ADD CONSTRAINT idempotency_keys_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_domains institution_domains_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_domains
    ADD CONSTRAINT institution_domains_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_function_overrides institution_function_overrides_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_function_overrides
    ADD CONSTRAINT institution_function_overrides_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: institution_persona_presence institution_persona_presence_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.institution_persona_presence
    ADD CONSTRAINT institution_persona_presence_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: keystore_keys keystore_keys_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.keystore_keys
    ADD CONSTRAINT keystore_keys_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: module_seats module_seats_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.module_seats
    ADD CONSTRAINT module_seats_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: module_seats module_seats_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.module_seats
    ADD CONSTRAINT module_seats_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: notification_audience notification_audience_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_audience
    ADD CONSTRAINT notification_audience_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: notification_audience_members notification_audience_members_notification_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_audience_members
    ADD CONSTRAINT notification_audience_members_notification_id_fkey FOREIGN KEY (notification_id) REFERENCES public.notifications(id);


--
-- Name: notification_audience notification_audience_notification_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_audience
    ADD CONSTRAINT notification_audience_notification_id_fkey FOREIGN KEY (notification_id) REFERENCES public.notifications(id);


--
-- Name: notification_deliveries notification_deliveries_notification_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_notification_id_fkey FOREIGN KEY (notification_id) REFERENCES public.notifications(id);


--
-- Name: notification_metrics notification_metrics_notification_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_metrics
    ADD CONSTRAINT notification_metrics_notification_id_fkey FOREIGN KEY (notification_id) REFERENCES public.notifications(id);


--
-- Name: notification_preferences notification_preferences_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_preferences
    ADD CONSTRAINT notification_preferences_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: notification_preferences notification_preferences_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_preferences
    ADD CONSTRAINT notification_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: notifications notifications_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id);


--
-- Name: scope_assignments org_assignments_bundle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_assignments
    ADD CONSTRAINT org_assignments_bundle_id_fkey FOREIGN KEY (bundle_id) REFERENCES public.role_bundles(id) ON DELETE CASCADE;


--
-- Name: scope_assignments org_assignments_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_assignments
    ADD CONSTRAINT org_assignments_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: scope_assignments org_assignments_org_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_assignments
    ADD CONSTRAINT org_assignments_org_unit_id_fkey FOREIGN KEY (scope_node_id) REFERENCES public.scope_nodes(id) ON DELETE CASCADE;


--
-- Name: scope_assignments org_assignments_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_assignments
    ADD CONSTRAINT org_assignments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: scope_nodes org_units_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_nodes
    ADD CONSTRAINT org_units_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: scope_nodes org_units_parent_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scope_nodes
    ADD CONSTRAINT org_units_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.scope_nodes(id) ON DELETE CASCADE;


--
-- Name: otp_verifications otp_verifications_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.otp_verifications
    ADD CONSTRAINT otp_verifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: period_grids period_grids_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.period_grids
    ADD CONSTRAINT period_grids_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: periods periods_grid_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.periods
    ADD CONSTRAINT periods_grid_id_fkey FOREIGN KEY (grid_id) REFERENCES public.period_grids(id) ON DELETE CASCADE;


--
-- Name: periods periods_slot_definition_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.periods
    ADD CONSTRAINT periods_slot_definition_id_fkey FOREIGN KEY (slot_definition_id) REFERENCES public.slot_definitions(id) ON DELETE SET NULL;


--
-- Name: programs programs_department_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.programs
    ADD CONSTRAINT programs_department_id_fkey FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE CASCADE;


--
-- Name: role_bundles role_bundles_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_bundles
    ADD CONSTRAINT role_bundles_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: room_spaces room_spaces_room_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.room_spaces
    ADD CONSTRAINT room_spaces_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE CASCADE;


--
-- Name: rooms rooms_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rooms
    ADD CONSTRAINT rooms_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: sections sections_program_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sections
    ADD CONSTRAINT sections_program_id_fkey FOREIGN KEY (program_id) REFERENCES public.programs(id) ON DELETE RESTRICT;


--
-- Name: security_events security_events_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.security_events
    ADD CONSTRAINT security_events_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE SET NULL;


--
-- Name: security_events security_events_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.security_events
    ADD CONSTRAINT security_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: slot_definitions slot_definitions_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.slot_definitions
    ADD CONSTRAINT slot_definitions_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: stored_notifications stored_notifications_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stored_notifications
    ADD CONSTRAINT stored_notifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: student_profiles student_profiles_department_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT student_profiles_department_id_fkey FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE RESTRICT;


--
-- Name: student_profiles student_profiles_program_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT student_profiles_program_id_fkey FOREIGN KEY (program_id) REFERENCES public.programs(id) ON DELETE RESTRICT;


--
-- Name: student_profiles student_profiles_section_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT student_profiles_section_id_fkey FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE SET NULL;


--
-- Name: student_profiles student_profiles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_profiles
    ADD CONSTRAINT student_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: time_patterns time_patterns_default_grid_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.time_patterns
    ADD CONSTRAINT time_patterns_default_grid_id_fkey FOREIGN KEY (default_grid_id) REFERENCES public.period_grids(id) ON DELETE SET NULL;


--
-- Name: time_patterns time_patterns_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.time_patterns
    ADD CONSTRAINT time_patterns_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE;


--
-- Name: timetable_slots timetable_slots_course_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_course_code_fkey FOREIGN KEY (course_code) REFERENCES public.courses(code) ON DELETE RESTRICT;


--
-- Name: timetable_slots timetable_slots_faculty_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_faculty_id_fkey FOREIGN KEY (faculty_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: timetable_slots timetable_slots_room_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.rooms(id) ON DELETE SET NULL;


--
-- Name: timetable_slots timetable_slots_section_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_section_id_fkey FOREIGN KEY (section_id) REFERENCES public.sections(id) ON DELETE CASCADE;


--
-- Name: timetable_slots timetable_slots_space_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.timetable_slots
    ADD CONSTRAINT timetable_slots_space_id_fkey FOREIGN KEY (space_id) REFERENCES public.room_spaces(id) ON DELETE SET NULL;


--
-- Name: users users_institution_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_institution_id_fkey FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE RESTRICT;


--
-- Name: academic_terms; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.academic_terms ENABLE ROW LEVEL SECURITY;

--
-- Name: admission_batches; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.admission_batches ENABLE ROW LEVEL SECURITY;

--
-- Name: admission_contacts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.admission_contacts ENABLE ROW LEVEL SECURITY;

--
-- Name: admissions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.admissions ENABLE ROW LEVEL SECURITY;

--
-- Name: alumni_records; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.alumni_records ENABLE ROW LEVEL SECURITY;

--
-- Name: api_keys; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.api_keys ENABLE ROW LEVEL SECURITY;

--
-- Name: artifact_usage; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.artifact_usage ENABLE ROW LEVEL SECURITY;

--
-- Name: artifacts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.artifacts ENABLE ROW LEVEL SECURITY;

--
-- Name: attendance_audit; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.attendance_audit ENABLE ROW LEVEL SECURITY;

--
-- Name: attendance_decisions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.attendance_decisions ENABLE ROW LEVEL SECURITY;

--
-- Name: attendance_records; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.attendance_records ENABLE ROW LEVEL SECURITY;

--
-- Name: attendance_sessions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.attendance_sessions ENABLE ROW LEVEL SECURITY;

--
-- Name: attendance_summary; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.attendance_summary ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_logs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;

--
-- Name: authority_documents; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.authority_documents ENABLE ROW LEVEL SECURITY;

--
-- Name: board_commands; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_commands ENABLE ROW LEVEL SECURITY;

--
-- Name: board_configs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_configs ENABLE ROW LEVEL SECURITY;

--
-- Name: board_drift_logs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_drift_logs ENABLE ROW LEVEL SECURITY;

--
-- Name: board_heartbeats; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_heartbeats ENABLE ROW LEVEL SECURITY;

--
-- Name: board_profiles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_profiles ENABLE ROW LEVEL SECURITY;

--
-- Name: board_update_logs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.board_update_logs ENABLE ROW LEVEL SECURITY;

--
-- Name: bus_boardings; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.bus_boardings ENABLE ROW LEVEL SECURITY;

--
-- Name: bus_devices; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.bus_devices ENABLE ROW LEVEL SECURITY;

--
-- Name: bus_positions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.bus_positions ENABLE ROW LEVEL SECURITY;

--
-- Name: bus_tap_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.bus_tap_events ENABLE ROW LEVEL SECURITY;

--
-- Name: bus_trips; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.bus_trips ENABLE ROW LEVEL SECURITY;

--
-- Name: calendar_actions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.calendar_actions ENABLE ROW LEVEL SECURITY;

--
-- Name: calendar_day_tasks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.calendar_day_tasks ENABLE ROW LEVEL SECURITY;

--
-- Name: calendar_days; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.calendar_days ENABLE ROW LEVEL SECURITY;

--
-- Name: calendar_declarations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.calendar_declarations ENABLE ROW LEVEL SECURITY;

--
-- Name: calendar_sources; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.calendar_sources ENABLE ROW LEVEL SECURITY;

--
-- Name: campuses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.campuses ENABLE ROW LEVEL SECURITY;

--
-- Name: checklist_instances; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.checklist_instances ENABLE ROW LEVEL SECURITY;

--
-- Name: checklist_items; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.checklist_items ENABLE ROW LEVEL SECURITY;

--
-- Name: checklist_templates; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.checklist_templates ENABLE ROW LEVEL SECURITY;

--
-- Name: course_outcomes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.course_outcomes ENABLE ROW LEVEL SECURITY;

--
-- Name: courses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.courses ENABLE ROW LEVEL SECURITY;

--
-- Name: departments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.departments ENABLE ROW LEVEL SECURITY;

--
-- Name: device_tokens; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.device_tokens ENABLE ROW LEVEL SECURITY;

--
-- Name: devices; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.devices ENABLE ROW LEVEL SECURITY;

--
-- Name: discipline_categories; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.discipline_categories ENABLE ROW LEVEL SECURITY;

--
-- Name: discipline_records; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.discipline_records ENABLE ROW LEVEL SECURITY;

--
-- Name: discipline_types; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.discipline_types ENABLE ROW LEVEL SECURITY;

--
-- Name: dnd_registry; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.dnd_registry ENABLE ROW LEVEL SECURITY;

--
-- Name: document_series; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.document_series ENABLE ROW LEVEL SECURITY;

--
-- Name: domain_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.domain_events ENABLE ROW LEVEL SECURITY;

--
-- Name: email_messages; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.email_messages ENABLE ROW LEVEL SECURITY;

--
-- Name: enrollment_import_queue; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.enrollment_import_queue ENABLE ROW LEVEL SECURITY;

--
-- Name: enrollments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.enrollments ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_cycles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_cycles ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_marks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_marks ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_registrations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_registrations ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_seating; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_seating ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_series; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_series ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_sessions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_sessions ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_subjects; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_subjects ENABLE ROW LEVEL SECURITY;

--
-- Name: exam_types; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exam_types ENABLE ROW LEVEL SECURITY;

--
-- Name: exit_clearances; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exit_clearances ENABLE ROW LEVEL SECURITY;

--
-- Name: exit_documents; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exit_documents ENABLE ROW LEVEL SECURITY;

--
-- Name: exit_requests; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.exit_requests ENABLE ROW LEVEL SECURITY;

--
-- Name: faculty_allocations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.faculty_allocations ENABLE ROW LEVEL SECURITY;

--
-- Name: faculty_period_alerts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.faculty_period_alerts ENABLE ROW LEVEL SECURITY;

--
-- Name: faculty_pins; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.faculty_pins ENABLE ROW LEVEL SECURITY;

--
-- Name: faculty_profiles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.faculty_profiles ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_adjustments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_adjustments ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_agreement_lines; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_agreement_lines ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_agreements; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_agreements ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_firms; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_firms ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_heads; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_heads ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_instalments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_instalments ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_receipts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_receipts ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_refunds; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_refunds ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_structure_lines; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_structure_lines ENABLE ROW LEVEL SECURITY;

--
-- Name: fee_structures; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.fee_structures ENABLE ROW LEVEL SECURITY;

--
-- Name: firmware_releases; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.firmware_releases ENABLE ROW LEVEL SECURITY;

--
-- Name: grade_bands; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.grade_bands ENABLE ROW LEVEL SECURITY;

--
-- Name: grade_scales; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.grade_scales ENABLE ROW LEVEL SECURITY;

--
-- Name: idempotency_keys; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.idempotency_keys ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_clients; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_clients ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_domains; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_domains ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_function_overrides; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_function_overrides ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_modules; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_modules ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_persona_presence; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_persona_presence ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_role_permissions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_role_permissions ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_roles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_roles ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_settings; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_settings ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_user_group_members; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_user_group_members ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_user_group_roles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_user_group_roles ENABLE ROW LEVEL SECURITY;

--
-- Name: institution_user_groups; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.institution_user_groups ENABLE ROW LEVEL SECURITY;

--
-- Name: lab_experiments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.lab_experiments ENABLE ROW LEVEL SECURITY;

--
-- Name: leave_requests; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.leave_requests ENABLE ROW LEVEL SECURITY;

--
-- Name: media_push_sessions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.media_push_sessions ENABLE ROW LEVEL SECURITY;

--
-- Name: module_seats; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.module_seats ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_audience; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_audience ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_audience_members; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_audience_members ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_channels; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_channels ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_deliveries; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_deliveries ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_metrics; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_metrics ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_preferences; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notification_preferences ENABLE ROW LEVEL SECURITY;

--
-- Name: notifications; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notifications ENABLE ROW LEVEL SECURITY;

--
-- Name: period_grids; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.period_grids ENABLE ROW LEVEL SECURITY;

--
-- Name: periods; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.periods ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_handovers platform_admin_insert; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY platform_admin_insert ON public.tenant_handovers FOR INSERT WITH CHECK ((current_setting('app.current_platform'::text, true) = 'true'::text));


--
-- Name: tenant_onboarding_records platform_admin_insert; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY platform_admin_insert ON public.tenant_onboarding_records FOR INSERT WITH CHECK ((current_setting('app.current_platform'::text, true) = 'true'::text));


--
-- Name: platform_audit_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.platform_audit_events ENABLE ROW LEVEL SECURITY;

--
-- Name: firmware_releases platform_only; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY platform_only ON public.firmware_releases USING ((current_setting('app.current_platform'::text, true) = 'true'::text));


--
-- Name: programs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.programs ENABLE ROW LEVEL SECURITY;

--
-- Name: regulations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.regulations ENABLE ROW LEVEL SECURITY;

--
-- Name: report_column_defs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.report_column_defs ENABLE ROW LEVEL SECURITY;

--
-- Name: report_definitions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.report_definitions ENABLE ROW LEVEL SECURITY;

--
-- Name: report_saved_views; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.report_saved_views ENABLE ROW LEVEL SECURITY;

--
-- Name: report_templates; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.report_templates ENABLE ROW LEVEL SECURITY;

--
-- Name: resources; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.resources ENABLE ROW LEVEL SECURITY;

--
-- Name: role_bundles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.role_bundles ENABLE ROW LEVEL SECURITY;

--
-- Name: role_capabilities; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.role_capabilities ENABLE ROW LEVEL SECURITY;

--
-- Name: role_capability_overrides; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.role_capability_overrides ENABLE ROW LEVEL SECURITY;

--
-- Name: room_spaces; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.room_spaces ENABLE ROW LEVEL SECURITY;

--
-- Name: rooms; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.rooms ENABLE ROW LEVEL SECURITY;

--
-- Name: scope_assignments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.scope_assignments ENABLE ROW LEVEL SECURITY;

--
-- Name: scope_nodes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.scope_nodes ENABLE ROW LEVEL SECURITY;

--
-- Name: sections; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.sections ENABLE ROW LEVEL SECURITY;

--
-- Name: security_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.security_events ENABLE ROW LEVEL SECURITY;

--
-- Name: session_attendees; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.session_attendees ENABLE ROW LEVEL SECURITY;

--
-- Name: slot_definitions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.slot_definitions ENABLE ROW LEVEL SECURITY;

--
-- Name: sms_messages; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.sms_messages ENABLE ROW LEVEL SECURITY;

--
-- Name: stored_notifications; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.stored_notifications ENABLE ROW LEVEL SECURITY;

--
-- Name: student_additional_info; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_additional_info ENABLE ROW LEVEL SECURITY;

--
-- Name: student_addresses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_addresses ENABLE ROW LEVEL SECURITY;

--
-- Name: student_documents; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_documents ENABLE ROW LEVEL SECURITY;

--
-- Name: student_family_photos; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_family_photos ENABLE ROW LEVEL SECURITY;

--
-- Name: student_guardians; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_guardians ENABLE ROW LEVEL SECURITY;

--
-- Name: student_illness_records; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_illness_records ENABLE ROW LEVEL SECURITY;

--
-- Name: student_medical_notes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_medical_notes ENABLE ROW LEVEL SECURITY;

--
-- Name: student_medical_observations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_medical_observations ENABLE ROW LEVEL SECURITY;

--
-- Name: student_notes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_notes ENABLE ROW LEVEL SECURITY;

--
-- Name: student_office_flags; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_office_flags ENABLE ROW LEVEL SECURITY;

--
-- Name: student_office_use; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_office_use ENABLE ROW LEVEL SECURITY;

--
-- Name: student_profiles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_profiles ENABLE ROW LEVEL SECURITY;

--
-- Name: student_promotions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_promotions ENABLE ROW LEVEL SECURITY;

--
-- Name: student_siblings; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_siblings ENABLE ROW LEVEL SECURITY;

--
-- Name: student_topic_bookmarks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_topic_bookmarks ENABLE ROW LEVEL SECURITY;

--
-- Name: student_transfers; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_transfers ENABLE ROW LEVEL SECURITY;

--
-- Name: student_withdrawals; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_withdrawals ENABLE ROW LEVEL SECURITY;

--
-- Name: subject_syllabi; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.subject_syllabi ENABLE ROW LEVEL SECURITY;

--
-- Name: subject_textbooks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.subject_textbooks ENABLE ROW LEVEL SECURITY;

--
-- Name: syllabus_topics; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.syllabus_topics ENABLE ROW LEVEL SECURITY;

--
-- Name: syllabus_units; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.syllabus_units ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_api_tokens; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.tenant_api_tokens ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_audit_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.tenant_audit_events ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_handovers; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.tenant_handovers ENABLE ROW LEVEL SECURITY;

--
-- Name: academic_terms tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.academic_terms USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: admission_batches tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.admission_batches USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: admission_contacts tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.admission_contacts USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: admissions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.admissions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: alumni_records tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.alumni_records USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: api_keys tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.api_keys USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: artifact_usage tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.artifact_usage USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: artifacts tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.artifacts USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: attendance_audit tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.attendance_audit USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: attendance_decisions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.attendance_decisions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: attendance_records tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.attendance_records USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: attendance_sessions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.attendance_sessions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: attendance_summary tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.attendance_summary USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: audit_logs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.audit_logs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: authority_documents tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.authority_documents USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_commands tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_commands USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_configs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_configs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_drift_logs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_drift_logs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_heartbeats tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_heartbeats USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_profiles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_profiles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: board_update_logs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.board_update_logs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: bus_boardings tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.bus_boardings USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: bus_devices tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.bus_devices USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: bus_positions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.bus_positions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: bus_tap_events tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.bus_tap_events USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: bus_trips tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.bus_trips USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: calendar_actions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.calendar_actions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: calendar_day_tasks tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.calendar_day_tasks USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: calendar_days tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.calendar_days USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: calendar_declarations tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.calendar_declarations USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: calendar_sources tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.calendar_sources USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: campuses tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.campuses USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: checklist_instances tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.checklist_instances USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: checklist_items tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.checklist_items USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: checklist_templates tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.checklist_templates USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: course_outcomes tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.course_outcomes USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: courses tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.courses USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: departments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.departments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: device_tokens tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.device_tokens USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: devices tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.devices USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: discipline_categories tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.discipline_categories USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: discipline_records tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.discipline_records USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: discipline_types tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.discipline_types USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: dnd_registry tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.dnd_registry USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: document_series tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.document_series USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: domain_events tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.domain_events USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: email_messages tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.email_messages USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: enrollment_import_queue tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.enrollment_import_queue USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: enrollments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.enrollments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_cycles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_cycles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_marks tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_marks USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_registrations tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_registrations USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_seating tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_seating USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_series tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_series USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_sessions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_sessions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_subjects tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_subjects USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exam_types tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exam_types USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exit_clearances tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exit_clearances USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exit_documents tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exit_documents USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: exit_requests tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.exit_requests USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: faculty_allocations tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.faculty_allocations USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: faculty_period_alerts tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.faculty_period_alerts USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: faculty_pins tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.faculty_pins USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: faculty_profiles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.faculty_profiles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_adjustments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_adjustments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_agreement_lines tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_agreement_lines USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_agreements tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_agreements USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_firms tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_firms USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_heads tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_heads USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_instalments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_instalments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_receipts tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_receipts USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_refunds tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_refunds USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_structure_lines tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_structure_lines USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: fee_structures tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.fee_structures USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: grade_bands tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.grade_bands USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: grade_scales tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.grade_scales USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: idempotency_keys tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.idempotency_keys USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_clients tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_clients USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_domains tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_domains USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_function_overrides tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_function_overrides USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_modules tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_modules USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_persona_presence tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_persona_presence USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_role_permissions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_role_permissions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_roles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_roles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_settings tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_settings USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_user_group_members tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_user_group_members USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_user_group_roles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_user_group_roles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: institution_user_groups tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.institution_user_groups USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: lab_experiments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.lab_experiments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: leave_requests tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.leave_requests USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: media_push_sessions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.media_push_sessions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: module_seats tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.module_seats USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_audience tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_audience USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_audience_members tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_audience_members USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_channels tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_channels USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_deliveries tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_deliveries USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_metrics tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_metrics USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notification_preferences tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notification_preferences USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: notifications tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.notifications USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: period_grids tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.period_grids USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: periods tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.periods USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: platform_audit_events tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.platform_audit_events USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: programs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.programs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: regulations tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.regulations USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: report_column_defs tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.report_column_defs USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: report_definitions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.report_definitions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: report_saved_views tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.report_saved_views USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: report_templates tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.report_templates USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: resources tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.resources USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: role_bundles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.role_bundles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: role_capabilities tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.role_capabilities USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: role_capability_overrides tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.role_capability_overrides USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: room_spaces tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.room_spaces USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: rooms tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.rooms USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: scope_assignments tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.scope_assignments USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: scope_nodes tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.scope_nodes USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: sections tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.sections USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: security_events tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.security_events USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: session_attendees tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.session_attendees USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: slot_definitions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.slot_definitions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: sms_messages tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.sms_messages USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: stored_notifications tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.stored_notifications USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_additional_info tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_additional_info USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_addresses tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_addresses USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_documents tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_documents USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_family_photos tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_family_photos USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_guardians tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_guardians USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_illness_records tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_illness_records USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_medical_notes tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_medical_notes USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_medical_observations tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_medical_observations USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_notes tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_notes USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_office_flags tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_office_flags USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_office_use tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_office_use USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_profiles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_profiles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_promotions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_promotions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_siblings tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_siblings USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_topic_bookmarks tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_topic_bookmarks USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_transfers tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_transfers USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: student_withdrawals tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.student_withdrawals USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: subject_syllabi tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.subject_syllabi USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: subject_textbooks tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.subject_textbooks USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: syllabus_topics tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.syllabus_topics USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: syllabus_units tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.syllabus_units USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_api_tokens tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.tenant_api_tokens USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_audit_events tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.tenant_audit_events USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_handovers tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.tenant_handovers FOR SELECT USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_onboarding_records tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.tenant_onboarding_records FOR SELECT USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_setup_drafts tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.tenant_setup_drafts USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: time_patterns tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.time_patterns USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: timetable_overrides tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.timetable_overrides USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: timetable_slots tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.timetable_slots USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: timetable_versions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.timetable_versions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: topic_completions tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.topic_completions USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: user_campuses tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.user_campuses USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: user_capability_overrides tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.user_capability_overrides USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: user_roles tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.user_roles USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: users tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.users USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: webhook_deliveries tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.webhook_deliveries USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: webhook_endpoints tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.webhook_endpoints USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: whatsapp_group_mappings tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.whatsapp_group_mappings USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: whatsapp_messages tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.whatsapp_messages USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: workflow_instances tenant_isolation; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY tenant_isolation ON public.workflow_instances USING (((current_setting('app.current_platform'::text, true) = 'true'::text) OR ((institution_id)::text = current_setting('app.current_institution_id'::text, true))));


--
-- Name: tenant_onboarding_records; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.tenant_onboarding_records ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_setup_drafts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.tenant_setup_drafts ENABLE ROW LEVEL SECURITY;

--
-- Name: time_patterns; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.time_patterns ENABLE ROW LEVEL SECURITY;

--
-- Name: timetable_overrides; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.timetable_overrides ENABLE ROW LEVEL SECURITY;

--
-- Name: timetable_slots; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.timetable_slots ENABLE ROW LEVEL SECURITY;

--
-- Name: timetable_versions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.timetable_versions ENABLE ROW LEVEL SECURITY;

--
-- Name: topic_completions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.topic_completions ENABLE ROW LEVEL SECURITY;

--
-- Name: user_campuses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.user_campuses ENABLE ROW LEVEL SECURITY;

--
-- Name: user_capability_overrides; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.user_capability_overrides ENABLE ROW LEVEL SECURITY;

--
-- Name: user_roles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.user_roles ENABLE ROW LEVEL SECURITY;

--
-- Name: users; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;

--
-- Name: webhook_deliveries; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.webhook_deliveries ENABLE ROW LEVEL SECURITY;

--
-- Name: webhook_endpoints; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.webhook_endpoints ENABLE ROW LEVEL SECURITY;

--
-- Name: whatsapp_group_mappings; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.whatsapp_group_mappings ENABLE ROW LEVEL SECURITY;

--
-- Name: whatsapp_messages; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.whatsapp_messages ENABLE ROW LEVEL SECURITY;

--
-- Name: workflow_instances; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.workflow_instances ENABLE ROW LEVEL SECURITY;

--
-- PostgreSQL database dump complete
--


