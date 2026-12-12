import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from .models import (AuditLog, Comment, Document, DocumentVersion, Tag, User, Workspace,
                     WorkspaceMember)
from .serializers import (AuditLogSerializer, CommentSerializer, DocumentSerializer,
                          MemberSerializer, TagSerializer, UserSerializer, VersionSerializer,
                          WorkspaceSerializer)


class Conflict(APIException):
    status_code = 409
    default_detail = "Resource already exists."


def as_uuid(value, name):
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ValidationError({name: "Must be a valid UUID."})


class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.order_by("created_at")
    serializer_class = UserSerializer
    http_method_names = ["get", "post"]


class WorkspaceViewSet(viewsets.ModelViewSet):
    queryset = (Workspace.objects.select_related("owner")
                .annotate(member_count=Count("members")).order_by("created_at"))
    serializer_class = WorkspaceSerializer
    http_method_names = ["get", "post"]

    def perform_create(self, serializer):
        with transaction.atomic():
            workspace = serializer.save()
            WorkspaceMember.objects.create(
                workspace=workspace, user=workspace.owner, role=WorkspaceMember.Role.ADMIN)
        workspace.member_count = 1

    @action(detail=True, methods=["get", "post"])
    def members(self, request, pk=None):
        workspace = self.get_object()
        if request.method == "GET":
            members = workspace.members.select_related("user").order_by("joined_at")
            return Response(MemberSerializer(members, many=True).data)
        serializer = MemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                serializer.save(workspace=workspace)
        except IntegrityError:
            raise Conflict("This user is already a member of the workspace.")
        return Response(serializer.data, status=201)

    @action(detail=True)
    def summary(self, request, pk=None):
        workspace = self.get_object()
        totals = Document.objects.filter(workspace=workspace).aggregate(
            document_count=Count("id", distinct=True), comment_count=Count("comments"))
        return Response({"member_count": workspace.member_count, **totals})


class DocumentViewSet(viewsets.ModelViewSet):
    queryset = (Document.objects.select_related("workspace", "created_by")
                .prefetch_related("tags"))
    serializer_class = DocumentSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action != "list":
            return qs
        params = self.request.query_params
        if workspace := params.get("workspace"):
            qs = qs.filter(workspace_id=as_uuid(workspace, "workspace"))
        if status := params.get("status"):
            if status not in Document.Status.values:
                raise ValidationError({"status": "Use draft, published or archived."})
            qs = qs.filter(status=status)
        if tag := params.get("tag"):
            ids = Tag.objects.filter(name__iexact=tag).values_list("documents", flat=True)
            qs = qs.filter(id__in=ids)
        if search := params.get("search"):
            qs = qs.filter(Q(title__icontains=search) | Q(content__icontains=search))
        return qs

    def check_can_edit(self, workspace, user):
        roles = [WorkspaceMember.Role.ADMIN, WorkspaceMember.Role.EDITOR]
        if not workspace.members.filter(user=user, role__in=roles).exists():
            raise PermissionDenied("Only admins and editors of this workspace can edit.")

    def save_version(self, document, user):
        # Lets you demonstrate a rollback: the document is saved, then we fail.
        if settings.DEBUG and self.request.headers.get("X-Demo-Rollback"):
            raise Conflict("Forced failure: the whole transaction was rolled back.")
        DocumentVersion.objects.create(
            document=document, content=document.content, saved_by=user,
            version_number=document.versions.count() + 1)

    def perform_create(self, serializer):
        data = serializer.validated_data
        self.check_can_edit(data["workspace"], data["created_by"])
        data.pop("saved_by", None)
        with transaction.atomic():
            document = serializer.save()
            self.save_version(document, document.created_by)

    def update(self, request, *args, **kwargs):
        pk = self.get_object().pk
        missing = {f: "This field is required." for f in ("content", "saved_by")
                   if f not in request.data}
        if missing:
            raise ValidationError(missing)
        with transaction.atomic():
            try:
                # Row lock stops two saves getting the same version number.
                document = Document.objects.select_for_update().get(pk=pk)
            except Document.DoesNotExist:
                raise NotFound("Document not found.")
            serializer = self.get_serializer(document, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            user = serializer.validated_data.pop("saved_by")
            serializer.validated_data.pop("workspace", None)
            serializer.validated_data.pop("created_by", None)
            self.check_can_edit(document.workspace, user)
            self.save_version(serializer.save(), user)
        return Response(serializer.data)

    @action(detail=True)
    def versions(self, request, pk=None):
        versions = (self.get_object().versions.select_related("saved_by", "document")
                    .order_by("version_number"))
        return Response(VersionSerializer(versions, many=True).data)

    @action(detail=True)
    def stats(self, request, pk=None):
        document = self.get_object()
        data = document.versions.aggregate(
            version_count=Count("id"), contributor_count=Count("saved_by", distinct=True))
        data.update(document.comments.aggregate(comment_count=Count("id")))
        return Response(data)

    @action(detail=True, methods=["post"])
    def tags(self, request, pk=None):
        document = self.get_object()
        names = request.data.get("tags")
        if not isinstance(names, list) or not names or not all(
                isinstance(n, str) and 0 < len(n.strip()) <= 100 for n in names):
            raise ValidationError({"tags": "Send a non-empty list of tag names."})
        with transaction.atomic():
            tags = [Tag.objects.get_or_create(name=n.strip())[0] for n in names]
            document.tags.add(*tags)
        return Response({"tags": list(document.tags.values_list("name", flat=True))})


class CommentViewSet(viewsets.ModelViewSet):
    queryset = Comment.objects.select_related("author", "document__workspace")
    serializer_class = CommentSerializer
    http_method_names = ["get", "post"]

    def list(self, request, *args, **kwargs):
        document = request.query_params.get("document")
        if not document:
            raise ValidationError({"document": "This query parameter is required."})
        document = as_uuid(document, "document")
        if not Document.objects.filter(id=document).exists():
            raise NotFound("Document not found.")
        children, top = {}, []
        for comment in self.get_queryset().filter(document_id=document):
            if comment.parent_id:
                children.setdefault(comment.parent_id, []).append(comment)
            else:
                top.append(comment)
        return Response(CommentSerializer(top, many=True, context={"children": children}).data)


class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.order_by("name")
    serializer_class = TagSerializer
    http_method_names = ["get", "post"]

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise Conflict("A tag with this name already exists.")


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("actor")
    serializer_class = AuditLogSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if actor := params.get("actor"):
            qs = qs.filter(actor_id=as_uuid(actor, "actor"))
        for name, lookup in (("from", "gte"), ("to", "lte")):
            if value := params.get(name):
                try:
                    day = parse_date(value)
                    moment = None if day else parse_datetime(value)
                except ValueError:
                    day = moment = None
                if day:
                    qs = qs.filter(**{f"timestamp__date__{lookup}": day})
                elif moment:
                    qs = qs.filter(**{f"timestamp__{lookup}": moment})
                else:
                    raise ValidationError({name: "Use YYYY-MM-DD or ISO 8601."})
        return qs
