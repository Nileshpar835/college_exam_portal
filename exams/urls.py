from django.urls import path
from . import views

app_name = 'exams'

urlpatterns = [
    path('', views.quiz_list, name='quiz_list'),
    path('create/', views.quiz_create, name='quiz_create'),
    path('<int:quiz_id>/', views.quiz_detail, name='quiz_detail'),
    path('<int:quiz_id>/edit/', views.quiz_edit, name='quiz_edit'),
    path('<int:quiz_id>/delete/', views.quiz_delete, name='quiz_delete'),
    path('<int:quiz_id>/toggle-publish/', views.quiz_toggle_publish, name='quiz_toggle_publish'),
    path('<int:quiz_id>/clone/', views.quiz_clone, name='quiz_clone'),
    path('<int:quiz_id>/attempt/', views.quiz_attempt, name='quiz_attempt'),
    path('<int:quiz_id>/violation/', views.record_tab_violation, name='record_violation'),
    path('result/<int:result_id>/', views.quiz_result, name='quiz_result'),
    path('results/', views.result_list, name='results'),
    path('results/export/', views.export_results_csv, name='export_results'),
    path('results/<int:result_id>/reset/', views.reset_attempt, name='reset_attempt'),

    # University courses & enrollments
    path('courses/', views.course_list, name='course_list'),
    path('courses/create/', views.course_create, name='course_create'),
    path('courses/<int:course_id>/', views.course_detail, name='course_detail'),
    path('courses/<int:course_id>/edit/', views.course_edit, name='course_edit'),
    path('courses/<int:course_id>/enroll/', views.course_enroll, name='course_enroll'),
    path('courses/<int:course_id>/unenroll/<int:enrollment_id>/', views.course_unenroll, name='course_unenroll'),
]
