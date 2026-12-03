from django import forms, template

register = template.Library()


@register.filter
def dakit_input(field, style=""):
    widget = field.field.widget
    if isinstance(widget, forms.CheckboxInput):
        return field.as_widget()
    if isinstance(widget, forms.Select):
        control = "dk-select"
    elif isinstance(widget, forms.Textarea):
        control = "dk-textarea"
    else:
        control = "dk-input"
    classes = f"{widget.attrs.get('class', '')} {control}".strip()
    attrs = {"class": classes}
    if style == "label_only":
        attrs["placeholder"] = ""
    return field.as_widget(attrs=attrs)
