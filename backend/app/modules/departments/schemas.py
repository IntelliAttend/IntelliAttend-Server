from pydantic import BaseModel, Field


class DepartmentResponse(BaseModel):
    id: str
    institution_id: str
    name: str
    code: str | None = None

    class Config:
        from_attributes = True


class CreateDepartmentRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=20)
    institution_id: str = Field("mrcet", max_length=20)
    name: str = Field(..., min_length=2, max_length=100)
    code: str = Field(..., min_length=2, max_length=10)


class UpdateDepartmentRequest(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    code: str | None = Field(None, min_length=2, max_length=10)
