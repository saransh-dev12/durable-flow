from django.apps import AppConfig


class WorkflowsConfig(AppConfig):
    name = "workflows"
    verbose_name = "Workflow definitions"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Importing a definition module registers its workflow with the engine.
        from . import application_pipeline, bench_chain, fault_demo  # noqa: F401
