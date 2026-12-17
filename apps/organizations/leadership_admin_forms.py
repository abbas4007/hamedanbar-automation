# HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1: only internal-manager choices are offered for new records.
from django import forms

from .leadership_models import AssociationLeadershipAssignment


class AssociationLeadershipAssignmentAdminForm(forms.ModelForm):
    """Explicit dropdown for known association-wide leadership positions."""

    role = forms.ChoiceField(
        label="مسئولیت مدیریتی",
        choices=((AssociationLeadershipAssignment.Role.INTERNAL_MANAGER, "مدیر داخلی"),),
        widget=forms.Select(attrs={"class": "vSelect"}),
    )

    class Meta:
        model = AssociationLeadershipAssignment
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membership"].label = "کارمند کانون"
        self.fields["association"].label = "کانون"
