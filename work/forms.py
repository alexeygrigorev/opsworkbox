from django import forms

from .models import SOP, Schedule, Task, TaskTemplate


class DateInput(forms.DateInput):
    input_type = "date"


class SOPForm(forms.ModelForm):
    class Meta:
        model = SOP
        fields = ["title", "body"]


class TemplateForm(forms.ModelForm):
    class Meta:
        model = TaskTemplate
        fields = ["title", "sop", "instructions"]

    def __init__(self, *args, owner, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sop"].queryset = SOP.objects.filter(owner=owner)


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title", "instructions", "due_on"]
        widgets = {"due_on": DateInput()}


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = Schedule
        fields = ["title", "instructions", "frequency", "starts_on", "active"]
        widgets = {"starts_on": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["starts_on"]
