#pragma once
#include "stdafx.h"
#include"M273N.H"
namespace simulator_2 {

	using namespace System;
	using namespace System::ComponentModel;
	using namespace System::Collections;
	using namespace System::Windows::Forms;
	using namespace System::Data;
	using namespace System::Drawing;
	
	/// <summary>
	/// Summary for MyForm1
	/// </summary>
	public ref class MyForm1 : public System::Windows::Forms::Form
	{
	public:
		MyForm1(void)
		{
			InitializeComponent();
			//
			//TODO: Add the constructor code here
			//
		}

	protected:
		/// <summary>
		/// Clean up any resources being used.
		/// </summary>
	
		~MyForm1()
		{
			if (components)
			{
				delete components;
			}
		}
	public: System::Windows::Forms::TextBox^  text_sim;
	private: System::Windows::Forms::Panel^  panel1;
	public: 
	private: System::Windows::Forms::Button^  button_min;
	private: System::Windows::Forms::Button^  button_close;
			 //public: System::Windows::Forms::TabControl::RemoveAll();
	protected: 

	protected: 

	protected: 

	private:
		/// <summary>
		/// Required designer variable.
		/// </summary>
		System::ComponentModel::Container ^components;

#pragma region Windows Form Designer generated code
		/// <summary>
		/// Required method for Designer support - do not modify
		/// the contents of sim method with the code editor.

		void InitializeComponent(void)
		{
			this->text_sim = (gcnew System::Windows::Forms::TextBox());
			this->panel1 = (gcnew System::Windows::Forms::Panel());
			this->button_min = (gcnew System::Windows::Forms::Button());
			this->button_close = (gcnew System::Windows::Forms::Button());
			this->panel1->SuspendLayout();
			this->SuspendLayout();
			// 
			// text_sim
			// 
			this->text_sim->Anchor = System::Windows::Forms::AnchorStyles::Left;
			this->text_sim->BackColor = System::Drawing::SystemColors::ActiveCaptionText;
			this->text_sim->BorderStyle = System::Windows::Forms::BorderStyle::FixedSingle;
			this->text_sim->Font = (gcnew System::Drawing::Font(L"Tahoma", 12, System::Drawing::FontStyle::Regular, System::Drawing::GraphicsUnit::Point, 
				static_cast<System::Byte>(0)));
			this->text_sim->ForeColor = System::Drawing::Color::White;
			this->text_sim->Location = System::Drawing::Point(0, 34);
			this->text_sim->Margin = System::Windows::Forms::Padding(4, 4, 4, 4);
			this->text_sim->Multiline = true;
			this->text_sim->Name = L"text_sim";
			this->text_sim->Size = System::Drawing::Size(883, 454);
			this->text_sim->TabIndex = 0;
			this->text_sim->TextChanged += gcnew System::EventHandler(this, &MyForm1::text_sim_TextChanged);
			// 
			// panel1
			// 
			this->panel1->BackColor = System::Drawing::Color::LightSteelBlue;
			this->panel1->Controls->Add(this->button_min);
			this->panel1->Controls->Add(this->button_close);
			this->panel1->Font = (gcnew System::Drawing::Font(L"Tahoma", 14));
			this->panel1->ForeColor = System::Drawing::Color::White;
			this->panel1->Location = System::Drawing::Point(0, 0);
			this->panel1->Margin = System::Windows::Forms::Padding(4, 4, 4, 4);
			this->panel1->Name = L"panel1";
			this->panel1->Size = System::Drawing::Size(883, 39);
			this->panel1->TabIndex = 1;
			// 
			// button_min
			// 
			this->button_min->BackColor = System::Drawing::Color::DarkRed;
			this->button_min->Font = (gcnew System::Drawing::Font(L"Tahoma", 14));
			this->button_min->ForeColor = System::Drawing::Color::White;
			this->button_min->Location = System::Drawing::Point(783, 0);
			this->button_min->Margin = System::Windows::Forms::Padding(4, 4, 4, 4);
			this->button_min->Name = L"button_min";
			this->button_min->Size = System::Drawing::Size(44, 39);
			this->button_min->TabIndex = 3;
			this->button_min->Text = L"-";
			this->button_min->UseVisualStyleBackColor = false;
			this->button_min->Click += gcnew System::EventHandler(this, &MyForm1::button_min_Click);
			// 
			// button_close
			// 
			this->button_close->BackColor = System::Drawing::Color::DarkRed;
			this->button_close->Font = (gcnew System::Drawing::Font(L"Tahoma", 14));
			this->button_close->ForeColor = System::Drawing::Color::White;
			this->button_close->Location = System::Drawing::Point(835, 0);
			this->button_close->Margin = System::Windows::Forms::Padding(4, 4, 4, 4);
			this->button_close->Name = L"button_close";
			this->button_close->Size = System::Drawing::Size(44, 39);
			this->button_close->TabIndex = 2;
			this->button_close->Text = L"X";
			this->button_close->UseVisualStyleBackColor = false;
			this->button_close->Click += gcnew System::EventHandler(this, &MyForm1::button_close_Click);
			// 
			// MyForm1
			// 
			this->AutoScaleDimensions = System::Drawing::SizeF(8, 16);
			this->AutoScaleMode = System::Windows::Forms::AutoScaleMode::Font;
			this->AutoValidate = System::Windows::Forms::AutoValidate::EnablePreventFocusChange;
			this->BackColor = System::Drawing::SystemColors::ActiveCaptionText;
			this->ClientSize = System::Drawing::Size(884, 492);
			this->ControlBox = false;
			this->Controls->Add(this->panel1);
			this->Controls->Add(this->text_sim);
			this->ForeColor = System::Drawing::SystemColors::ActiveBorder;
			this->FormBorderStyle = System::Windows::Forms::FormBorderStyle::None;
			this->Margin = System::Windows::Forms::Padding(4, 4, 4, 4);
			this->Name = L"MyForm1";
			this->StartPosition = System::Windows::Forms::FormStartPosition::Manual;
			this->Text = L"MyForm1";
			this->Load += gcnew System::EventHandler(this, &MyForm1::MyForm1_Load);
			this->panel1->ResumeLayout(false);
			this->ResumeLayout(false);
			this->PerformLayout();

		}
		
		
#pragma endregion
	private: System::Void MyForm1_Load(System::Object^  sender, System::EventArgs^  e) {
				             	
			 }
	public:System::Void print_S()
		   {


		   }

	private: System::Void text_sim_TextChanged(System::Object^  sender, System::EventArgs^  e) {
				// text_sim->Refresh();
			 }
	private: System::Void button_close_Click(System::Object^  sender, System::EventArgs^  e) {
				 System::Windows::Forms::Application::Restart();
			 }
private: System::Void button_min_Click(System::Object^  sender, System::EventArgs^  e) {
			 this->WindowState = FormWindowState::Minimized;

		 }
};
}
