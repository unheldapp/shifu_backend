from django.test import TestCase
from django.urls import reverse


class DecisionspaceHealthCheckTest(TestCase):
    """Test cases for decisionspace health check endpoint."""
    
    def test_health_check_endpoint(self):
        """Test that health check endpoint returns correct response."""
        url = reverse('decisionspace:health_check')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(
            str(response.content, encoding='utf8'),
            {
                'service': 'decisionspace',
                'status': 'healthy',
                'message': 'Decision Space service is running'
            }
        )

