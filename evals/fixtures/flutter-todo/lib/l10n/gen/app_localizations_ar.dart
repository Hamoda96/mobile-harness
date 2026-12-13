// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Arabic (`ar`).
class AppLocalizationsAr extends AppLocalizations {
  AppLocalizationsAr([String locale = 'ar']) : super(locale);

  @override
  String get appTitle => 'المهام';

  @override
  String get newTodoHint => 'ما المطلوب؟';

  @override
  String get addTodo => 'إضافة';

  @override
  String get emptyList => 'لا شيء لتفعله';

  @override
  String remaining(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count متبقية',
      one: 'مهمة واحدة متبقية',
      zero: 'تم كل شيء',
    );
    return '$_temp0';
  }
}
