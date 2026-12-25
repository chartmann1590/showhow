"""Tests for HTTP exception handling: HTTPExceptions keep their status codes, other exceptions return 500."""
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient


@pytest.fixture
def app_with_buggy_handler():
    """A minimal FastAPI app with the buggy catch-all handler (current state)."""
    app = FastAPI()

    # This is the buggy handler from showhow/main.py lines 33-37
    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception):
        return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)

    @app.get("/http-404")
    def not_found():
        raise HTTPException(404, "No such endpoint.")

    @app.get("/http-403")
    def forbidden():
        raise HTTPException(403, "Only admins can do that.")

    @app.get("/http-401")
    def unauthorized():
        raise HTTPException(401, "Sign in to continue.")

    @app.get("/http-400")
    def bad_request():
        raise HTTPException(400, "Your current password isn't right.")

    @app.get("/generic-error")
    def generic_error():
        raise ValueError("Something unexpected went wrong.")

    return app


@pytest.fixture
def app_with_fixed_handler():
    """A minimal FastAPI app with the fixed exception handler (after the fix)."""
    app = FastAPI()

    # Fixed: HTTPException should be handled separately and keep its status code
    @app.exception_handler(HTTPException)
    def http_exception_handler(request: Request, exc: HTTPException):
        return JSONResponse({"detail": exc.detail}, exc.status_code)

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception):
        return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)

    @app.get("/http-404")
    def not_found():
        raise HTTPException(404, "No such endpoint.")

    @app.get("/http-403")
    def forbidden():
        raise HTTPException(403, "Only admins can do that.")

    @app.get("/http-401")
    def unauthorized():
        raise HTTPException(401, "Sign in to continue.")

    @app.get("/http-400")
    def bad_request():
        raise HTTPException(400, "Your current password isn't right.")

    @app.get("/generic-error")
    def generic_error():
        raise ValueError("Something unexpected went wrong.")

    return app


def test_buggy_handler_converts_http_exceptions_to_500(app_with_buggy_handler):
    """
    With the buggy handler, HTTPExceptions are caught by the generic Exception handler
    and converted to 500 responses instead of keeping their status codes.
    """
    client = TestClient(app_with_buggy_handler, raise_server_exceptions=False)

    # These should return 404, 403, 401, 400 but return 500 due to the bug
    response = client.get("/http-404")
    assert response.status_code == 500, "Bug: HTTPException(404) was converted to 500"
    
    response = client.get("/http-403")
    assert response.status_code == 500, "Bug: HTTPException(403) was converted to 500"
    
    response = client.get("/http-401")
    assert response.status_code == 500, "Bug: HTTPException(401) was converted to 500"
    
    response = client.get("/http-400")
    assert response.status_code == 500, "Bug: HTTPException(400) was converted to 500"


def test_fixed_handler_preserves_http_exception_status_codes(app_with_fixed_handler):
    """
    With the fixed handler, HTTPExceptions keep their original status codes.
    """
    client = TestClient(app_with_fixed_handler, raise_server_exceptions=False)

    # These should now return their original status codes
    response = client.get("/http-404")
    assert response.status_code == 404
    
    response = client.get("/http-403")
    assert response.status_code == 403
    
    response = client.get("/http-401")
    assert response.status_code == 401
    
    response = client.get("/http-400")
    assert response.status_code == 400


def test_generic_exceptions_still_return_500_with_fix(app_with_fixed_handler):
    """Non-HTTPException exceptions should still be caught and return 500."""
    client = TestClient(app_with_fixed_handler, raise_server_exceptions=False)
    response = client.get("/generic-error")
    assert response.status_code == 500



