from django.urls import path

from api import auth_views, views

urlpatterns = [
    path("health", views.HealthView.as_view(), name="health"),
    path("auth/csrf", auth_views.csrf_view, name="auth-csrf"),
    path("auth/config", auth_views.config_view, name="auth-config"),
    path("auth/login", auth_views.login_view, name="auth-login"),
    path("auth/logout", auth_views.logout_view, name="auth-logout"),
    path("auth/me", auth_views.me_view, name="auth-me"),
    path("workflows", views.WorkflowsView.as_view(), name="workflows"),
    path("runs", views.RunCollectionView.as_view(), name="runs"),
    path("runs/<uuid:run_id>", views.RunDetailView.as_view(), name="run-detail"),
    path("runs/<uuid:run_id>/events", views.RunEventsView.as_view(), name="run-events"),
    path("runs/<uuid:run_id>/signals/<str:name>", views.RunSignalView.as_view(), name="run-signal"),
    path("runs/<uuid:run_id>/cancel", views.RunCancelView.as_view(), name="run-cancel"),
    path("runs/<uuid:run_id>/replay", views.RunReplayView.as_view(), name="run-replay"),
    path("dashboard/pipeline", views.PipelineDashboardView.as_view(), name="dashboard-pipeline"),
    path("tick", views.TickView.as_view(), name="tick"),
]
