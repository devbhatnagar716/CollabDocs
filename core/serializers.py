from rest_framework import serializers

from .models import (AuditLog, Comment, Document, DocumentVersion, Tag, User, Workspace,
                     WorkspaceMember)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = "__all__"

    def validate_email(self, value):
        value = value.lower()
        if "@" not in value:
            raise serializers.ValidationError("Enter a valid email address.")
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate_phone(self, value):
        if not value.lstrip("+").isdigit() or len(value) < 10:
            raise serializers.ValidationError("Phone must have 10-15 digits.")
        return value


class WorkspaceSerializer(serializers.ModelSerializer):
    member_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Workspace
        fields = "__all__"


class MemberSerializer(serializers.ModelSerializer):
    user_detail = UserSerializer(source="user", read_only=True)

    class Meta:
        model = WorkspaceMember
        fields = ["id", "workspace", "user", "user_detail", "role", "joined_at"]
        read_only_fields = ["workspace"]
        validators = []  # duplicates are caught as IntegrityError -> 409


class DocumentSerializer(serializers.ModelSerializer):
    tags = serializers.SerializerMethodField()
    saved_by = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), write_only=True, required=False)

    class Meta:
        model = Document
        fields = "__all__"
        extra_kwargs = {"created_by": {"required": True, "allow_null": False}}

    def get_tags(self, obj):
        return [tag.name for tag in obj.tags.all()]

    def validate(self, attrs):
        workspace = self.instance.workspace if self.instance else attrs["workspace"]
        if not workspace.is_active:
            raise serializers.ValidationError("This workspace is inactive.")
        return attrs


class VersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentVersion
        fields = "__all__"


class CommentSerializer(serializers.ModelSerializer):
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = "__all__"
        extra_kwargs = {"author": {"required": True, "allow_null": False}}

    def get_replies(self, obj):
        children = self.context.get("children", {}).get(obj.id, [])
        return CommentSerializer(children, many=True, context=self.context).data

    def validate(self, attrs):
        document, parent = attrs["document"], attrs.get("parent")
        if parent and parent.document_id != document.id:
            raise serializers.ValidationError(
                {"parent": "Parent comment belongs to a different document."})
        if not document.workspace.members.filter(user=attrs["author"]).exists():
            raise serializers.ValidationError(
                {"author": "Author is not a member of this workspace."})
        return attrs


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "name"]
        extra_kwargs = {"name": {"validators": []}}  # duplicates -> 409


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = "__all__"
