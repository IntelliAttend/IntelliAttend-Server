from app.models.attendance_session import AttendanceSession
from app.models.department import Device
from app.models.enrollment import Enrollment


def idx(m):
    return sorted(i.name for i in m.__table__.indexes)


print("attendance_sessions:", idx(AttendanceSession))
print("devices           :", idx(Device))
print("enrollments       :", idx(Enrollment))
