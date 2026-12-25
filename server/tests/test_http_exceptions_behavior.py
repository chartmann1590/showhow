"""Test actual behavior of HTTPException handling in the showhow app.

This test verifies that:
1. HTTPException status codes are preserved (not converted to 500)
2. Generic exceptions are caught and return 500
"""
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient


def test_http_exception_handler_preserves_status_codes():
    """Test that HTTPException status codes are preserved with the showhow exception handler pattern."""
    app = FastAPI()
    
    # Add the showhow-style exception handler
    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception):
        # This is what the showhow handler does - report and return 500
        return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)
    
    # Add test routes
    @app.get("/test-404")
    def test_404():
        raise HTTPException(status_code=404, detail="Not found")
    
    @app.get("/test-403")
    def test_403():
        raise HTTPException(status_code=403, detail="Forbidden")
    
    @app.get("/test-401")
    def test_401():
        raise HTTPException(status_code=401, detail="Unauthorized")
    
    @app.get("/test-400")
    def test_400():
        raise HTTPException(status_code=400, detail="Bad request")
    
    @app.get("/test-generic")
    def test_generic():
        raise ValueError("Generic error")
    
    # Use raise_server_exceptions=False to see actual response behavior
    client = TestClient(app, raise_server_exceptions=False)
    
    # Test that HTTPException status codes are preserved
    response = client.get("/test-404")
    assert response.status_code == 404, f"Expected 404, got {response.status_code}"
    assert response.json()["detail"] == "Not found"
    
    response = client.get("/test-403")
    assert response.status_code == 403, f"Expected 403, got {response.status_code}"
    assert response.json()["detail"] == "Forbidden"
    
    response = client.get("/test-401")
    assert response.status_code == 401, f"Expected 401, got {response.status_code}"
    assert response.json()["detail"] == "Unauthorized"
    
    response = client.get("/test-400")
    assert response.status_code == 400, f"Expected 400, got {response.status_code}"
    assert response.json()["detail"] == "Bad request"
    
    # Test that generic exceptions return 500
    response = client.get("/test-generic")
    assert response.status_code == 500, f"Expected 500, got {response.status_code}"
    assert "Something went wrong" in response.json()["detail"]


def test_showhow_app_http_exception_preserves_status_codes(app):
    """Test that the showhow app preserves HTTPException status codes."""
    # Use raise_server_exceptions=False to see actual response behavior
    client = TestClient(app, raise_server_exceptions=False)
    
    # Test that HTTPException from unknown API endpoint returns 404 (not 500)
    response = client.get("/api/nonexistent-endpoint")
    assert response.status_code == 404, f"Expected 404, got {response.status_code}"
    assert response.json()["detail"] == "No such endpoint."
