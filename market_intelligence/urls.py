from django.urls import path

from .prediction_views import PricePredictionAPIView
from .views import (
    CommodityListAPIView,
    CurrentMarketPriceAPIView,
    FairPriceAdvisorAPIView,
    MandiListAPIView,
    MarketPriceDetailAPIView,
    MarketPriceHistoryAPIView,
)


app_name = "market_intelligence"


urlpatterns = [
    path(
        "commodities/",
        CommodityListAPIView.as_view(),
        name="commodity-list",
    ),

    path(
        "mandis/",
        MandiListAPIView.as_view(),
        name="mandi-list",
    ),

    path(
        "prices/",
        CurrentMarketPriceAPIView.as_view(),
        name="current-market-prices",
    ),

    path(
        "latest/",
        MarketPriceDetailAPIView.as_view(),
        name="latest-market-price",
    ),

    path(
        "history/",
        MarketPriceHistoryAPIView.as_view(),
        name="market-price-history",
    ),

    # AI Price Prediction
    path(
        "predict/",
        PricePredictionAPIView.as_view(),
        name="price-prediction",
    ),

    path(
        "fair-price-advisor/",
        FairPriceAdvisorAPIView.as_view(),
        name="fair-price-advisor",
    ),
]
