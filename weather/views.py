import requests
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_weather(request):
    city = request.GET.get("city")
    latitude = request.GET.get("latitude")
    longitude = request.GET.get("longitude")

    try:
        if city:
            geo_url = "https://geocoding-api.open-meteo.com/v1/search"

            geo_response = requests.get(
                geo_url,
                params={
                    "name": city,
                    "count": 1,
                    "language": "en",
                    "format": "json",
                },
                timeout=10,
            )
            geo_response.raise_for_status()
            geo_data = geo_response.json()

            results = geo_data.get("results", [])

            if not results:
                return Response(
                    {"success": False, "error": "City not found"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            location = results[0]
            latitude = location["latitude"]
            longitude = location["longitude"]
            city_name = location.get("name", city)
            country = location.get("country", "")

        else:
            if not latitude or not longitude:
                return Response(
                    {
                        "success": False,
                        "error": "city or latitude/longitude is required",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            city_name = "Current Location"
            country = ""

        weather_url = "https://api.open-meteo.com/v1/forecast"

        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,rain,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
        }

        weather_response = requests.get(weather_url, params=params, timeout=10)
        weather_response.raise_for_status()

        data = weather_response.json()

        return Response(
            {
                "success": True,
                "location": f"{city_name}, {country}".strip(", "),
                "current": data.get("current", {}),
                "daily": data.get("daily", {}),
            },
            status=status.HTTP_200_OK,
        )

    except requests.exceptions.RequestException as e:
        return Response(
            {
                "success": False,
                "error": "Weather service unavailable",
                "details": str(e),
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )