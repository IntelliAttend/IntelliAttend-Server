from app.models.academic_term import AcademicTerm
from app.models.attendance_session import (
    AttendanceRecord,
    AttendanceSession,
    AttendanceSummary,
)
from app.models.base import Base
from app.models.board_config import BoardConfig
from app.models.board_drift_log import BoardDriftLog
from app.models.board_heartbeat import BoardHeartbeat
from app.models.board_profile import BoardProfile
from app.models.board_update_log import BoardUpdateLog
from app.models.calendar_day import CalendarDay
from app.models.department import Course, Department, Device, Program, Room, Section
from app.models.device_token import DeviceToken
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.faculty_allocation import FacultyAllocation
from app.models.faculty_period_alert import FacultyPeriodAlert
from app.models.faculty_profile import FacultyProfile
from app.models.hostel import (
    Hostel,
    HostelAllocation,
    HostelAllocationHistory,
    HostelAttendance,
    HostelBedAllocationHistory,
    HostelBedTemporaryAvailability,
    HostelBlock,
    HostelFloor,
    HostelGuestAllocation,
    HostelGuestRecord,
    HostelLeaveRecord,
    HostelRoom,
    HostelSeat,
    HostelSeatBlock,
    HostelItem,
    HostelItemInventory,
    HostelPlan,
    HostelPlanItem,
    HostelPlanPurchase,
    HostelPlanPurchaseItem,
    RoomCategory,
)
from app.models.institution import Institution
from app.models.institution_client import InstitutionClient
from app.models.institution_domain import InstitutionDomain
from app.models.institution_module import InstitutionModule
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
    MealSession,
    MealPlan,
    MealPlanItem,
    MealPlanRequirement,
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
from app.models.notification import StoredNotification
from app.models.notification_audience import NotificationAudience, NotificationAudienceMember
from app.models.notification_delivery import NotificationDelivery
from app.models.notification_master import NotificationMaster
from app.models.notification_metric import NotificationMetric
from app.models.notification_preference import NotificationPreference
from app.models.period_grid import Period, PeriodGrid, TimePattern
from app.models.platform_admin import PlatformAdmin
from app.models.platform_audit import PlatformAuditEvent
from app.models.resource import Resource
from app.models.role_capability import RoleCapability
from app.models.slot_definition import SlotDefinition
from app.models.student_profile import StudentProfile
from app.models.syllabus import (
    CourseOutcome,
    LabExperiment,
    Regulation,
    SubjectSyllabus,
    SubjectTextbook,
    SyllabusUnit,
    TopicCompletion,
)
from app.models.transport import BusBoarding, BusDevice, BusPosition, BusTrip
from app.models.user import User
from app.models.user_role_assignment import UserRoleAssignment

__all__ = [
    "Base",
    "AcademicTerm",
    "CalendarDay",
    "Institution",
    "InstitutionClient",
    "InstitutionDomain",
    "InstitutionModule",
    "PlatformAdmin",
    "PlatformAuditEvent",
    "RoleCapability",
    "User",
    "UserRoleAssignment",
    "Hostel",
    "HostelBlock",
    "HostelFloor",
    "RoomCategory",
    "HostelRoom",
    "HostelSeat",
    "HostelAllocation",
    "HostelAllocationHistory",
    "HostelAttendance",
    "HostelBedAllocationHistory",
    "HostelBedTemporaryAvailability",
    "HostelGuestAllocation",
    "HostelGuestRecord",
    "HostelLeaveRecord",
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
    # Syllabus & Curriculum
    "Regulation",
    "SubjectSyllabus",
    "SyllabusUnit",
    "LabExperiment",
    "SubjectTextbook",
    "CourseOutcome",
    "TopicCompletion",
]
