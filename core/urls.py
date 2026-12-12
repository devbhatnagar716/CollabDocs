from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("users", views.UserViewSet)
router.register("workspaces", views.WorkspaceViewSet)
router.register("documents", views.DocumentViewSet)
router.register("comments", views.CommentViewSet)
router.register("tags", views.TagViewSet)
router.register("audit-logs", views.AuditLogViewSet)
urlpatterns = router.urls
