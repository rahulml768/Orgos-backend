from typing import Any, Optional
from fastapi.responses import JSONResponse


def success(data: Any = None, message: str = "Success", status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": True, "message": message, "data": data}
    )


def error(message: str, code: str = "ERROR", status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "code": code, "message": message, "data": None}
    )


def paginated(data: list, total: int, page: int, limit: int) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "success": True,
            "data": data,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "pages": -(-total // limit),
            }
        }
    )
