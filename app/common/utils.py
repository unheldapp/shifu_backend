"""
Common utilities shared across all microservices.
"""
from django.http import JsonResponse


def create_response(data=None, message="Success", status_code=200, errors=None):
    """
    Standardized API response format.
    
    Args:
        data: Response data
        message: Response message
        status_code: HTTP status code
        errors: List of errors (if any)
    
    Returns:
        JsonResponse with standardized format
    """
    response_data = {
        'message': message,
        'status_code': status_code,
    }
    
    if data is not None:
        response_data['data'] = data
    
    if errors:
        response_data['errors'] = errors
    
    return JsonResponse(response_data, status=status_code)

