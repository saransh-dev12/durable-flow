from accounts.roles import OPERATOR, role_for
from rest_framework.permissions import BasePermission


class IsViewer(BasePermission):
    message = "Sign in with a viewer or operator account."

    def has_permission(self, request, view):
        return role_for(request.user) is not None


class IsOperator(BasePermission):
    message = "This action requires an operator account."

    def has_permission(self, request, view):
        return role_for(request.user) == OPERATOR
