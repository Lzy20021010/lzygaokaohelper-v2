from django.urls import path
from .views import *
from .views.rankapi import rank_recommend

urlpatterns = [
    # path('api/limit_ve_university/', limit_ve_university, name='limit_ve_university'),
    path('api/candidate-types/', get_candidate_types, name='get_candidate_types'),
    path('api/admission-codes/', get_admission_codes, name='get_admission_codes'),
    # path('api/filter_universities/', filter_universities, name='filter_universities'),
    path('api/unified_university_api/', unified_university_api, name='unified_university_api'),
    path('api/admission-majors/', admission_majors_api, name='admission_majors_api'),
    path('api/admission-major-groups/', admission_major_groups_api, name='admission_major_groups_api'),
    path('api/admission-data/resolve/', resolve_admission_data_ids, name='resolve_admission_data_ids'),
    path('api/preference-options/', preference_options_api, name='preference_options_api'),
    path('api/filter-options/', filter_options_api, name='filter_options_api'),
    path('api/rank-recommend/', rank_recommend, name='rank_recommend'),
]
