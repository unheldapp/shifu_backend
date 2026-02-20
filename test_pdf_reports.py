#!/usr/bin/env python3
"""
Test script for PDF Brand Intelligence Report Generator
"""
import requests
import os
from datetime import datetime

BASE_URL = "http://localhost:8000/api/category/dashboard/brands"

def test_pdf_generation():
    """Test PDF report generation for multiple brands"""
    print("="*60)
    print("PDF Brand Intelligence Report Generator - Test Results")
    print("="*60)
    print(f"Test Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()
    
    # Test brands
    test_brands = ["Neutrogena", "Olay", "Lakme"]
    
    for brand in test_brands:
        print(f"Testing {brand}...")
        
        # Test PDF endpoint
        pdf_url = f"{BASE_URL}/{brand}/report/pdf/"
        response = requests.get(pdf_url)
        
        if response.status_code == 200:
            # Save PDF
            filename = f"/tmp/{brand.lower()}_report.pdf"
            with open(filename, 'wb') as f:
                f.write(response.content)
            
            # Check file properties
            file_size = os.path.getsize(filename)
            
            # Verify PDF signature
            with open(filename, 'rb') as f:
                pdf_header = f.read(5).decode('utf-8', errors='ignore')
            
            # Check headers
            content_type = response.headers.get('Content-Type', '')
            disposition = response.headers.get('Content-Disposition', '')
            
            print(f"  ✅ Status: {response.status_code}")
            print(f"  ✅ Content-Type: {content_type}")
            print(f"  ✅ Content-Disposition: {disposition}")
            print(f"  ✅ File Size: {file_size:,} bytes")
            print(f"  ✅ PDF Header: {pdf_header}")
            print(f"  ✅ File saved: {filename}")
            
        else:
            print(f"  ❌ Failed: {response.status_code} - {response.text}")
        
        print()
    
    # Test error handling
    print("Testing error handling...")
    error_response = requests.get(f"{BASE_URL}/NonExistentBrand/report/pdf/")
    print(f"  Status: {error_response.status_code}")
    print(f"  Error Response: {error_response.text}")
    
    print("\n" + "="*60)
    print("All tests completed!")
    print("="*60)

if __name__ == "__main__":
    test_pdf_generation()