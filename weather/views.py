import logging

import requests
from decouple import config
from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status


class _RedactWeatherURL(logging.Filter):
    def filter(self, record):
        # urllib3 debug and retry messages can contain the request target,
        # including the provider's appid query parameter.
        message = record.getMessage().lower()
        if "appid=" in message or "appid%3d" in message:
            record.msg = "HTTP request details withheld because they contain credentials"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return True


for _logger_name in ("urllib3.connectionpool", "urllib3.util.retry", "urllib3.poolmanager"):
    _logger = logging.getLogger(_logger_name)
    if not any(isinstance(item, _RedactWeatherURL) for item in _logger.filters):
        _logger.addFilter(_RedactWeatherURL())


@api_view(["GET"])
@permission_classes([AllowAny])
def get_weather(request):
    city = request.GET.get("city")
    latitude = request.GET.get("latitude")
    longitude = request.GET.get("longitude")

    api_key = config("OPENWEATHER_API_KEY", default=None)

    if not api_key:
        return Response(
            {"success": False, "error": "OpenWeatherMap API key missing"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    cache_key = f"openweather_{city.strip().lower() if city else latitude}_{longitude or ''}"
    cached_weather = cache.get(cache_key)

    if cached_weather:
        return Response(cached_weather, status=status.HTTP_200_OK)

    try:
        if city and city.strip():
            weather_response = requests.get(
                "https://api.openweathermap.org/data/2.5/weather",
                params={
                    "q": f"{city.strip()},PK",
                    "appid": api_key,
                    "units": "metric",
                },
                timeout=10,
            )
        else:
            if not latitude or not longitude:
                return Response(
                    {
                        "success": False,
                        "error": "city or latitude/longitude is required",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            weather_response = requests.get(
                "https://api.openweathermap.org/data/2.5/weather",
                params={
                    "lat": latitude,
                    "lon": longitude,
                    "appid": api_key,
                    "units": "metric",
                },
                timeout=10,
            )

        if weather_response.status_code == 404:
            return Response(
                {"success": False, "error": "City not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        weather_response.raise_for_status()
        data = weather_response.json()

        lat = data.get("coord", {}).get("lat")
        lon = data.get("coord", {}).get("lon")

        forecast_response = requests.get(
            "https://api.openweathermap.org/data/2.5/forecast",
            params={
                "lat": lat,
                "lon": lon,
                "appid": api_key,
                "units": "metric",
            },
            timeout=10,
        )

        forecast_response.raise_for_status()
        forecast_data = forecast_response.json()

        forecast_list = []

        for item in forecast_data.get("list", [])[:8]:
            forecast_list.append(
                {
                    "time": item.get("dt_txt"),
                    "temperature": item.get("main", {}).get("temp"),
                    "feels_like": item.get("main", {}).get("feels_like"),
                    "humidity": item.get("main", {}).get("humidity"),
                    "rain_chance": round(item.get("pop", 0) * 100),
                    "description": item.get("weather", [{}])[0].get("description"),
                    "weather_main": item.get("weather", [{}])[0].get("main"),
                    "icon": item.get("weather", [{}])[0].get("icon"),
                    "clouds": item.get("clouds", {}).get("all"),
                    "rain_volume": item.get("rain", {}).get("3h", 0),
                }
            )

        response_data = {
            "success": True,
            "location": f"{data.get('name', 'Unknown')}, {data.get('sys', {}).get('country', '')}".strip(", "),
            "coordinates": {
                "latitude": lat,
                "longitude": lon,
            },
            "current": {
                "temperature": data.get("main", {}).get("temp"),
                "feels_like": data.get("main", {}).get("feels_like"),
                "humidity": data.get("main", {}).get("humidity"),
                "pressure": data.get("main", {}).get("pressure"),
                "wind_speed": data.get("wind", {}).get("speed"),
                "description": data.get("weather", [{}])[0].get("description"),
                "icon": data.get("weather", [{}])[0].get("icon"),
                "weather_main": data.get("weather", [{}])[0].get("main"),
                "clouds": data.get("clouds", {}).get("all"),
            },
            "forecast": forecast_list,
        }

        cache.set(cache_key, response_data, timeout=60 * 30)

        return Response(response_data, status=status.HTTP_200_OK)

    except requests.exceptions.RequestException:
        return Response(
            {
                "success": False,
                "error": "Weather service unavailable",
                "details": "Unable to retrieve weather data from the provider.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
