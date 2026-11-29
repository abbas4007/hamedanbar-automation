from django import forms

from .leadership_models import AssociationLeadershipAssignment


class AssociationLeadershipAssignmentAdminForm(forms.ModelForm):
    """Explicit dropdown for known association-wide leadership positions."""

    role = forms.ChoiceField(
        label="سمت سازمانی",
        choices=AssociationLeadershipAssignment.Role.choices,
        widget=forms.Select(attrs={"class": "vSelect"}),
    )

    class Meta:
        model = AssociationLeadershipAssignment
        fields = "__all__"
