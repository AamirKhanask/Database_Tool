import warnings

# openpyxl is only used to READ files here (the template is edited at XML level), so its notice about
# Excel extensions it cannot re-save does not apply and would only confuse.
warnings.filterwarnings("ignore", message="Data Validation extension is not supported")
warnings.filterwarnings("ignore", message="Workbook contains no default style")
