from app.models.academic_term import AcademicTerm
from app.models.accounts import (
    Account,
    AccountHead,
    AccountOpening,
    AccountsAuditEvent,
    AccountsNotificationHistory,
    AccountsNotificationSetting,
    AccountsSettings,
    Cheque,
    ChequeEvent,
    FinancialYear,
    FuelEntry,
    FuelMaster,
    LedgerEntry,
    PayeeType,
    Vehicle,
    VehicleExpense,
    Voucher,
    VoucherLine,
    VoucherSequence,
)
from app.models.additional_info import StudentAdditionalInfo
from app.models.admission import Admission
from app.models.admission_batch import AdmissionBatch
from app.models.admission_info import AdmissionContact, StudentAddress, StudentGuardian
from app.models.artifact import Artifact, ArtifactUsage
from app.models.artifact_capture_code import ArtifactCaptureCode
from app.models.attendance_session import (
    AttendanceAudit,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSummary,
)
from app.models.authority_document import AuthorityDocument
from app.models.base import Base
from app.models.board_command import BoardCommand
from app.models.board_config import BoardConfig
from app.models.board_drift_log import BoardDriftLog
from app.models.board_heartbeat import BoardHeartbeat
from app.models.board_profile import BoardProfile
from app.models.board_security_event import BoardSecurityEvent
from app.models.board_update_log import BoardUpdateLog
from app.models.calendar_day import CalendarDay
from app.models.campus import Campus
from app.models.checklist import ChecklistInstance, ChecklistItem, ChecklistTemplate
from app.models.department import Course, CourseOffering, Department, Device, Program, Room, Section
from app.models.device_token import DeviceToken
from app.models.discipline import DisciplineCategory, DisciplineRecord, DisciplineType
from app.models.document import StudentDocument
from app.models.document_series import DocumentSeries
from app.models.domain_event import DomainEventRecord
from app.models.employee import Employee, EmployeeEmploymentEvent, EmployeeOnboardingInvitation
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.exam import (
    ExamCycle,
    ExamMark,
    ExamRegistration,
    ExamSeating,
    ExamSubject,
    ExamType,
    GradeBand,
    GradeScale,
)
from app.models.exam_management import (
    ExamFinalPaperSelection,
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperPdf,
    ExamPaperQuestion,
    ExamPaperReview,
    ExamPaperReviewComment,
    ExamPaperSection,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
    ExamTemplateAsset,
)
from app.models.exam_series import ExamSeries
from app.models.exit import ExitClearance, ExitDocument, ExitRequest
from app.models.faculty_allocation import FacultyAllocation
from app.models.faculty_period_alert import FacultyPeriodAlert
from app.models.faculty_profile import FacultyProfile
from app.models.family_photo import StudentFamilyPhoto
from app.models.fee import (
    FeeAdjustment,
    FeeAgreement,
    FeeAgreementLine,
    FeeFirm,
    FeeHead,
    FeeInstalment,
    FeeReceipt,
    FeeRefund,
    FeeStructure,
    FeeStructureLine,
)
from app.models.fee_settlement import FeeReceiptAllocation, OrgSettlementTransfer
from app.models.firmware_release import FirmwareRelease
from app.models.hostel import (
    Hostel,
    HostelAllocation,
    HostelAllocationHistory,
    HostelBedAllocationHistory,
    HostelBedTemporaryAvailability,
    HostelBlock,
    HostelFloor,
    HostelGuestAllocation,
    HostelGuestRecord,
    HostelItem,
    HostelItemInventory,
    HostelPlan,
    HostelPlanItem,
    HostelPlanPurchase,
    HostelPlanPurchaseItem,
    HostelRoom,
    HostelSeat,
    HostelSeatBlock,
    RoomCategory,
)
from app.models.id_card import IdCardDomain, IdCardOrder, IdCardTemplate
from app.models.idcard_platform import (
    IdcardConfigurationAudit,
    IdcardFeatureCatalog,
    IdcardInstitutionAudit,
    IdcardInstitutionFeature,
    IdcardInstitutionSettings,
    IdcardInstitutionTemplate,
    IdcardPlatformAdminRole,
    IdcardQrConfiguration,
    IdcardRfidSettings,
    IdcardTemplateBlueprint,
    IdcardTemplateVersion,
    IdcardWorkflowConfig,
    IdcardWorkflowPreset,
)
from app.models.idcard_user_access import IdcardInstitutionAdmin, IdcardUserCapability
from app.models.idempotency import IdempotencyKey
from app.models.institution import Institution
from app.models.institution_client import InstitutionClient
from app.models.institution_domain import InstitutionDomain
from app.models.institution_module import InstitutionModule
from app.models.institution_persona import InstitutionPersona
from app.models.institution_role import (
    InstitutionRole,
    InstitutionRolePermission,
    UserCapabilityOverride,
    UserRole,
)
from app.models.institution_setting import InstitutionSetting
from app.models.institution_user_group import (
    InstitutionUserGroup,
    InstitutionUserGroupMember,
    InstitutionUserGroupRole,
)
from app.models.integration import ApiKey, WebhookDelivery, WebhookEndpoint
from app.models.inventory import StockLocation, Supplier, Unit, UnitConversion
from app.models.kitchen import (
    DailyMealCount,
    HostelMember,
    Ingredient,
    IngredientCategory,
    IngredientUnitConversion,
    KitchenAuditEvent,
    KitchenConsumption,
    KitchenConsumptionItem,
    KitchenIssue,
    KitchenIssueItem,
    KitchenStockBalance,
    KitchenStockBatch,
    KitchenStockLedger,
    KitchenWastage,
    KitchenWastageItem,
    MealPlan,
    MealPlanItem,
    MealPlanRequirement,
    MealSession,
    Menu,
    MenuItem,
    PurchasePlan,
    PurchasePlanItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Recipe,
    RecipeIngredient,
    RecipeVersion,
)
from app.models.leave_request import LeaveRequest
from app.models.media_push import MediaPushSession
from app.models.medical_record import (
    StudentIllnessRecord,
    StudentMedicalNote,
    StudentMedicalObservation,
)
from app.models.messaging import DndEntry, NotificationChannel, SmsMessage
from app.models.module_seat import ModuleSeat
from app.models.notification import StoredNotification
from app.models.notification_audience import NotificationAudience, NotificationAudienceMember
from app.models.notification_delivery import NotificationDelivery
from app.models.notification_master import NotificationMaster
from app.models.notification_metric import NotificationMetric
from app.models.notification_preference import NotificationPreference
from app.models.office_use import StudentOfficeFlag, StudentOfficeUse
from app.models.org_cost_allocation import OrgCostAllocation
from app.models.org_shared_service import OrgSharedService
from app.models.org_structure import RoleBundle, ScopeAssignment, ScopeNode
from app.models.organization import Organization
from app.models.organization_domain import OrganizationDomain
from app.models.organization_member import OrganizationMember
from app.models.period_grid import Period, PeriodGrid, TimePattern
from app.models.phone_otp import PhoneOtpChallenge
from app.models.plan_definition import PlanDefinition
from app.models.platform_admin import PlatformAdmin
from app.models.platform_audit import PlatformAuditEvent
from app.models.progression import AlumniRecord, StudentPromotion, StudentTransfer
from app.models.report import ReportColumnDef, ReportDefinition, ReportSavedView, ReportTemplate
from app.models.resource import Resource
from app.models.rfid import (
    RfidAccessPolicy,
    RfidAssignment,
    RfidCardEvent,
    RfidPhysicalCard,
    RfidReader,
    RfidTapEvent,
    RfidUidBlacklist,
    RfidZone,
)
from app.models.role_capability import RoleCapability
from app.models.role_capability_override import RoleCapabilityOverride
from app.models.sibling import StudentSibling
from app.models.slot_definition import SlotDefinition
from app.models.staff_invitation import StaffInvitation
from app.models.stores import (
    ItemCategory,
    StockBalance,
    StockBatch,
    StockLedger,
    StoreCustomer,
    StoreDocument,
    StoreDocumentItem,
    StoreItem,
    StoresAuditEvent,
    StoreTaxRate,
)
from app.models.student_expenses import (
    ExpenseCategory,
    MessAttendance,
    StudentDeposit,
    StudentExpenseAccount,
    StudentExpenseItem,
    StudentExpenseLedger,
    StudentExpensesAuditEvent,
    StudentExpenseTransaction,
    StudentPayback,
)
from app.models.student_note import StudentNote
from app.models.student_profile import StudentProfile
from app.models.support_session import PlatformSupportSession
from app.models.syllabus import (
    CourseOutcome,
    LabExperiment,
    Regulation,
    SubjectSyllabus,
    SubjectTextbook,
    SyllabusUnit,
    TopicCompletion,
)
from app.models.tenant_api_token import TenantApiToken
from app.models.tenant_audit import TenantAuditEvent
from app.models.tenant_handover import TenantHandover
from app.models.tenant_onboarding_record import TenantOnboardingRecord
from app.models.tenant_setup_draft import TenantSetupDraft
from app.models.timetable_version import TimetableEntry, TimetableEntryOverride, TimetableVersion
from app.models.transport import (
    BusBoarding,
    BusDevice,
    BusPosition,
    BusTrip,
    TransportPassenger,
    TransportZone,
)
from app.models.user import User
from app.models.user_campus import UserCampus
from app.models.user_role_assignment import UserRoleAssignment
from app.models.withdrawal import StudentWithdrawal
from app.models.workflow import WorkflowDefinition, WorkflowInstance, WorkflowTransition

__all__ = [
    "IdempotencyKey",
    "Base",
    "Artifact",
    "ArtifactUsage",
    "ArtifactCaptureCode",
    "AlumniRecord",
    "ApiKey",
    "DisciplineCategory",
    "DisciplineRecord",
    "DisciplineType",
    "DndEntry",
    "ExamCycle",
    "ExamMark",
    "ExamPaper",
    "ExamPaperAssignment",
    "ExamPaperGroup",
    "ExamFinalPaperSelection",
    "ExamPaperQuestion",
    "ExamPaperSection",
    "ExamPaperSubmission",
    "ExamPaperVersion",
    "ExamRegistration",
    "ExamSeating",
    "ExamSubject",
    "ExamTemplate",
    "ExamTemplateAsset",
    "ExamType",
    "Examination",
    "ExitClearance",
    "ExitDocument",
    "Employee",
    "EmployeeEmploymentEvent",
    "EmployeeOnboardingInvitation",
    "ExitRequest",
    "FeeAdjustment",
    "GradeBand",
    "WebhookDelivery",
    "WebhookEndpoint",
    "StudentWithdrawal",
    "ReportColumnDef",
    "ReportDefinition",
    "ReportSavedView",
    "ReportTemplate",
    "NotificationChannel",
    "SmsMessage",
    "StudentPromotion",
    "StudentTransfer",
    "GradeScale",
    "FeeAgreement",
    "FeeAgreementLine",
    "FeeFirm",
    "FeeHead",
    "FeeInstalment",
    "FeeReceipt",
    "FeeRefund",
    "FeeStructure",
    "FeeStructureLine",
    "Admission",
    "PhoneOtpChallenge",
    "AdmissionContact",
    "StudentAddress",
    "StudentAdditionalInfo",
    "StudentDocument",
    "StudentFamilyPhoto",
    "StudentGuardian",
    "StudentIllnessRecord",
    "StudentNote",
    "StudentOfficeFlag",
    "StudentOfficeUse",
    "StudentSibling",
    "StudentMedicalNote",
    "StudentMedicalObservation",
    "ChecklistInstance",
    "ChecklistItem",
    "ChecklistTemplate",
    "DomainEventRecord",
    "DocumentSeries",
    "WorkflowDefinition",
    "WorkflowInstance",
    "WorkflowTransition",
    "AcademicTerm",
    "AdmissionBatch",
    "AuthorityDocument",
    "ExamSeries",
    "CalendarDay",
    "Campus",
    "Institution",
    "InstitutionClient",
    "InstitutionDomain",
    "InstitutionModule",
    "InstitutionRole",
    "InstitutionUserGroup",
    "InstitutionUserGroupMember",
    "InstitutionUserGroupRole",
    "TenantApiToken",
    "InstitutionRolePermission",
    "InstitutionSetting",
    "PlatformAdmin",
    "PlatformAuditEvent",
    "InstitutionPersona",
    "ScopeAssignment",
    "ModuleSeat",
    "TenantAuditEvent",
    "TenantHandover",
    "TenantOnboardingRecord",
    "TenantSetupDraft",
    "ScopeNode",
    "OrgCostAllocation",
    "OrgSharedService",
    "FeeReceiptAllocation",
    "OrgSettlementTransfer",
    "Organization",
    "OrganizationDomain",
    "OrganizationMember",
    "PlanDefinition",
    "RoleBundle",
    "PlatformSupportSession",
    "IdcardInstitutionAdmin",
    "IdcardUserCapability",
    "IdCardTemplate",
    "IdCardOrder",
    "IdCardDomain",
    "IdcardPlatformAdminRole",
    "IdcardConfigurationAudit",
    "IdcardTemplateBlueprint",
    "IdcardTemplateVersion",
    "IdcardInstitutionTemplate",
    "IdcardInstitutionSettings",
    "IdcardRfidSettings",
    "IdcardWorkflowConfig",
    "IdcardInstitutionAudit",
    "IdcardFeatureCatalog",
    "IdcardInstitutionFeature",
    "IdcardQrConfiguration",
    "IdcardWorkflowPreset",
    "RfidPhysicalCard",
    "RfidAssignment",
    "RfidUidBlacklist",
    "RfidCardEvent",
    "RfidZone",
    "RfidReader",
    "RfidAccessPolicy",
    "RfidTapEvent",
    "RoleCapability",
    "RoleCapabilityOverride",
    "UserCapabilityOverride",
    "UserRole",
    "User",
    "UserCampus",
    "StudentProfile",
    "FacultyProfile",
    "BoardProfile",
    "BoardDriftLog",
    "BoardHeartbeat",
    "Department",
    "Program",
    "Section",
    "Course",
    "Room",
    "Device",
    "Enrollment",
    "TimetableSlot",
    "FacultyAllocation",
    "SlotDefinition",
    "PeriodGrid",
    "Period",
    "TimePattern",
    "AttendanceSession",
    "AttendanceRecord",
    "AttendanceSummary",
    "StoredNotification",
    "NotificationMaster",
    "NotificationDelivery",
    "NotificationPreference",
    "NotificationAudience",
    "NotificationAudienceMember",
    "NotificationMetric",
    "DeviceToken",
    "Resource",
    "BoardConfig",
    "BoardUpdateLog",
    "FacultyPeriodAlert",
    "MediaPushSession",
    "Regulation",
    "SubjectSyllabus",
    "SyllabusUnit",
    "LabExperiment",
    "SubjectTextbook",
    "CourseOutcome",
    "TopicCompletion",
    "Account",
    "AccountHead",
    "AccountOpening",
    "AccountsAuditEvent",
    "AccountsNotificationHistory",
    "AccountsNotificationSetting",
    "AccountsSettings",
    "Cheque",
    "ChequeEvent",
    "FuelMaster",
    "FinancialYear",
    "FuelEntry",
    "LedgerEntry",
    "PayeeType",
    "Vehicle",
    "VehicleExpense",
    "Voucher",
    "VoucherLine",
    "VoucherSequence",
    "UserRoleAssignment",
    "Hostel",
    "HostelBlock",
    "HostelFloor",
    "RoomCategory",
    "HostelRoom",
    "HostelSeat",
    "HostelAllocation",
    "HostelAllocationHistory",
    "HostelBedAllocationHistory",
    "HostelBedTemporaryAvailability",
    "HostelGuestAllocation",
    "HostelGuestRecord",
    "HostelSeatBlock",
    "HostelItem",
    "HostelItemInventory",
    "HostelPlan",
    "HostelPlanItem",
    "HostelPlanPurchase",
    "HostelPlanPurchaseItem",
    "StockLocation",
    "Unit",
    "UnitConversion",
    "Supplier",
    "IngredientCategory",
    "Ingredient",
    "IngredientUnitConversion",
    "HostelMember",
    "MealSession",
    "DailyMealCount",
    "Menu",
    "MenuItem",
    "Recipe",
    "RecipeVersion",
    "RecipeIngredient",
    "MealPlan",
    "MealPlanItem",
    "MealPlanRequirement",
    "KitchenStockBatch",
    "KitchenStockBalance",
    "KitchenStockLedger",
    "PurchasePlan",
    "PurchasePlanItem",
    "PurchaseReceipt",
    "PurchaseReceiptItem",
    "KitchenIssue",
    "KitchenIssueItem",
    "KitchenConsumption",
    "KitchenConsumptionItem",
    "KitchenWastage",
    "KitchenWastageItem",
    "KitchenAuditEvent",
    "ItemCategory",
    "StoreItem",
    "StoreCustomer",
    "StoreTaxRate",
    "StockBatch",
    "StockBalance",
    "StockLedger",
    "StoreDocument",
    "StoreDocumentItem",
    "StoresAuditEvent",
    "ExpenseCategory",
    "MessAttendance",
    "StudentDeposit",
    "StudentExpenseAccount",
    "StudentExpenseItem",
    "StudentExpenseLedger",
    "StudentExpenseTransaction",
    "StudentExpensesAuditEvent",
    "StudentPayback",
    "AttendanceAudit",
]
