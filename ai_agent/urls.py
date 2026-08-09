from django.urls import path

from ai_agent.views import AIChatView


urlpatterns = [
    path(
        "chat/",
        AIChatView.as_view(),
        name="ai-chat",
    ),
]